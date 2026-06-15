package com.weightshelf.flink;

import com.weightshelf.common.model.PositionReading;
import com.weightshelf.common.model.PositionWeight;
import com.weightshelf.common.model.ShelfSnapshot;
import org.apache.flink.api.common.functions.RichFlatMapFunction;
import org.apache.flink.util.Collector;

public class SnapshotExpandFlatMap extends RichFlatMapFunction<ShelfSnapshot, PositionReading> {

  private static final long serialVersionUID = 1L;

  @Override
  public void flatMap(ShelfSnapshot snap, Collector<PositionReading> out) {
    long now = System.currentTimeMillis();
    for (PositionWeight pw : snap.getPositions()) {
      if (pw.getId() == null) {
        continue;
      }
      out.collect(
          new PositionReading(
              snap.getStoreId(),
              snap.getShelfId(),
              snap.getZoneId(),
              pw.getId(),
              pw.getWeightGrams(),
              snap.getDeviceTsEpochMillis(),
              snap.getSnapshotId(),
              now));
    }
  }
}
