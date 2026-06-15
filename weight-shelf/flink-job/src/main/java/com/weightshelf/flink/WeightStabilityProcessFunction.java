package com.weightshelf.flink;

import com.weightshelf.common.model.DetectedWeightAction;
import com.weightshelf.common.model.PositionReading;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.List;
import java.util.UUID;
import org.apache.flink.api.common.state.ListState;
import org.apache.flink.api.common.state.ListStateDescriptor;
import org.apache.flink.api.common.state.ValueState;
import org.apache.flink.api.common.state.ValueStateDescriptor;
import org.apache.flink.api.common.typeinfo.Types;
import org.apache.flink.api.java.tuple.Tuple2;
import org.apache.flink.configuration.Configuration;
import org.apache.flink.streaming.api.functions.KeyedProcessFunction;
import org.apache.flink.util.Collector;

/**
 * Rolling median over recent readings + cluster stability to suppress noise, then emit take /
 * put-back when a new stable plateau differs from baseline by more than {@code actionThresholdGrams}.
 */
public class WeightStabilityProcessFunction extends KeyedProcessFunction<String, PositionReading, DetectedWeightAction> {

  private static final long serialVersionUID = 1L;

  private final ShelfJobConfig cfg;

  private transient ListState<Tuple2<Long, Double>> readingsState;
  private transient ValueState<Double> baselineState;
  private transient ValueState<Double> clusterMedianState;
  private transient ValueState<Integer> clusterStreakState;
  private transient ValueState<Long> clusterStartTsState;
  private transient ValueState<Long> clusterEndTsState;

  public WeightStabilityProcessFunction(ShelfJobConfig cfg) {
    this.cfg = cfg;
  }

  @Override
  public void open(Configuration parameters) {
    readingsState =
        getRuntimeContext()
            .getListState(
                new ListStateDescriptor<>("readings", Types.TUPLE(Types.LONG, Types.DOUBLE)));
    baselineState = getRuntimeContext().getState(new ValueStateDescriptor<>("baseline", Types.DOUBLE));
    clusterMedianState = getRuntimeContext().getState(new ValueStateDescriptor<>("clusterMedian", Types.DOUBLE));
    clusterStreakState = getRuntimeContext().getState(new ValueStateDescriptor<>("clusterStreak", Types.INT));
    clusterStartTsState = getRuntimeContext().getState(new ValueStateDescriptor<>("clusterStartTs", Types.LONG));
    clusterEndTsState = getRuntimeContext().getState(new ValueStateDescriptor<>("clusterEndTs", Types.LONG));
  }

  @Override
  public void processElement(PositionReading r, Context ctx, Collector<DetectedWeightAction> out)
      throws Exception {
    readingsState.add(Tuple2.of(r.getDeviceTsEpochMillis(), r.getWeightGrams()));

    List<Tuple2<Long, Double>> buf = new ArrayList<>();
    for (Tuple2<Long, Double> t : readingsState.get()) {
      buf.add(t);
    }
    buf.sort(Comparator.comparingLong(a -> a.f0));
    int max = cfg.maxReadingsBuffer();
    if (buf.size() > max) {
      buf = new ArrayList<>(buf.subList(buf.size() - max, buf.size()));
      readingsState.clear();
      for (Tuple2<Long, Double> t : buf) {
        readingsState.add(t);
      }
    }

    if (buf.size() < cfg.minReadings()) {
      return;
    }

    int w = Math.min(cfg.medianWindow(), buf.size());
    List<Tuple2<Long, Double>> tail = buf.subList(buf.size() - w, buf.size());
    List<Double> weights = new ArrayList<>();
    for (Tuple2<Long, Double> t : tail) {
      weights.add(t.f1);
    }
    double med = median(weights);
    long minTs = tail.stream().mapToLong(t -> t.f0).min().orElse(r.getDeviceTsEpochMillis());
    long maxTs = tail.stream().mapToLong(t -> t.f0).max().orElse(r.getDeviceTsEpochMillis());

    Double baseline = baselineState.value();
    if (baseline == null) {
      baselineState.update(med);
      resetCluster();
      return;
    }

    if (Math.abs(med - baseline) < cfg.actionThresholdGrams()) {
      resetCluster();
      return;
    }

    Double clusterMed = clusterMedianState.value();
    Integer streak = clusterStreakState.value();
    if (streak == null) streak = 0;
    if (clusterMed == null || Math.abs(med - clusterMed) > cfg.clusterEpsilonGrams()) {
      clusterMedianState.update(med);
      clusterStreakState.update(1);
      clusterStartTsState.update(minTs);
      clusterEndTsState.update(maxTs);
      return;
    }

    streak = streak + 1;
    double merged = (clusterMed * (streak - 1) + med) / streak;
    clusterMedianState.update(merged);
    clusterStreakState.update(streak);
    Long startTs = clusterStartTsState.value();
    if (startTs == null) {
      clusterStartTsState.update(minTs);
    }
    clusterEndTsState.update(maxTs);

    if (streak < cfg.stableClusterCount()) {
      return;
    }

    double newStable = clusterMedianState.value();
    if (Math.abs(newStable - baseline) < cfg.actionThresholdGrams()) {
      resetCluster();
      return;
    }

    double delta = newStable - baseline;
    DetectedWeightAction.ActionType type =
        delta < 0 ? DetectedWeightAction.ActionType.TAKE : DetectedWeightAction.ActionType.PUT_BACK;

    DetectedWeightAction action = new DetectedWeightAction();
    action.setActionId(UUID.randomUUID().toString());
    action.setStoreId(r.getStoreId());
    action.setShelfId(r.getShelfId());
    action.setZoneId(r.getZoneId());
    action.setPositionId(r.getPositionId());
    action.setActionType(type);
    action.setDeltaWeightGrams(delta);
    action.setFromWeightGrams(baseline);
    action.setToWeightGrams(newStable);
    Long sf = clusterStartTsState.value();
    action.setStableFromTsEpochMillis(sf != null ? sf : minTs);
    action.setStableToTsEpochMillis(clusterEndTsState.value() != null ? clusterEndTsState.value() : maxTs);
    action.setEventTsEpochMillis(r.getDeviceTsEpochMillis());
    action.setProcessingTsEpochMillis(System.currentTimeMillis());

    out.collect(action);
    baselineState.update(newStable);
    resetCluster();
  }

  private void resetCluster() throws Exception {
    clusterMedianState.clear();
    clusterStreakState.clear();
    clusterStartTsState.clear();
    clusterEndTsState.clear();
  }

  private static double median(List<Double> values) {
    List<Double> copy = new ArrayList<>(values);
    Collections.sort(copy);
    int n = copy.size();
    if (n == 0) {
      return Double.NaN;
    }
    int mid = n / 2;
    if (n % 2 == 1) {
      return copy.get(mid);
    }
    return (copy.get(mid - 1) + copy.get(mid)) / 2.0;
  }
}
