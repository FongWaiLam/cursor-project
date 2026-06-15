package com.weightshelf.flink;

import com.weightshelf.common.model.DetectedWeightAction;
import com.weightshelf.common.model.PositionReading;
import com.weightshelf.common.model.PositionState;
import com.weightshelf.common.model.ShelfAction;
import com.weightshelf.common.model.ShelfSnapshot;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.concurrent.TimeUnit;
import org.apache.flink.api.common.eventtime.WatermarkStrategy;
import org.apache.flink.connector.base.DeliveryGuarantee;
import org.apache.flink.connector.kafka.sink.KafkaRecordSerializationSchema;
import org.apache.flink.connector.kafka.sink.KafkaSink;
import org.apache.flink.connector.kafka.source.KafkaSource;
import org.apache.flink.connector.kafka.source.enumerator.initializer.OffsetsInitializer;
import org.apache.flink.api.common.serialization.SerializationSchema;
import org.apache.flink.api.common.serialization.SimpleStringSchema;
import org.apache.flink.streaming.api.datastream.AsyncDataStream;
import org.apache.flink.streaming.api.datastream.DataStream;
import org.apache.flink.streaming.api.datastream.SingleOutputStreamOperator;
import org.apache.flink.streaming.api.environment.StreamExecutionEnvironment;
import org.apache.flink.util.OutputTag;

/**
 * Entry point: consumes {@code shelf.snapshots.raw}, detects take/put-back per position, enriches
 * with catalog, writes {@code shelf.actions} and {@code shelf.position_state}.
 */
public final class ShelfActionJob {

  public static void main(String[] args) throws Exception {
    ShelfJobConfig cfg = ShelfJobConfig.fromArgs(args);

    StreamExecutionEnvironment env = StreamExecutionEnvironment.getExecutionEnvironment();
    env.enableCheckpointing(cfg.checkpointIntervalMs());

    OutputTag<String> invalidTag = new OutputTag<>("invalid-snapshots") {};

    KafkaSource<String> kafkaSource =
        KafkaSource.<String>builder()
            .setBootstrapServers(cfg.bootstrapServers())
            .setTopics(cfg.rawTopic())
            .setGroupId(cfg.consumerGroupId())
            .setStartingOffsets(OffsetsInitializer.earliest())
            .setValueOnlyDeserializer(new SimpleStringSchema())
            .build();

    DataStream<String> raw =
        env.fromSource(kafkaSource, WatermarkStrategy.noWatermarks(), "kafka-raw-snapshots");

    SingleOutputStreamOperator<ShelfSnapshot> snapshots =
        raw.process(new SnapshotParseProcessFunction(invalidTag)).name("parse-snapshots");

    DataStream<String> invalid = snapshots.getSideOutput(invalidTag);
    invalid.sinkTo(
            KafkaSink.<String>builder()
                .setBootstrapServers(cfg.bootstrapServers())
                .setRecordSerializer(
                    KafkaRecordSerializationSchema.builder()
                        .setTopic(cfg.invalidTopic())
                        .setValueSerializationSchema(new SimpleStringSchema())
                        .build())
                .setDeliveryGuarantee(DeliveryGuarantee.AT_LEAST_ONCE)
                .build())
        .name("sink-invalid");

    DataStream<PositionReading> readings =
        snapshots.flatMap(new SnapshotExpandFlatMap()).name("expand-positions");

    WatermarkStrategy<PositionReading> wm =
        WatermarkStrategy.<PositionReading>forBoundedOutOfOrderness(
                Duration.ofMillis(cfg.watermarkMaxOutOfOrderMs()))
            .withTimestampAssigner(
                (r, ts) -> {
                  long t = r.getDeviceTsEpochMillis();
                  return t > 0 ? t : r.getIngestionTsEpochMillis();
                });

    DataStream<PositionReading> timed = readings.assignTimestampsAndWatermarks(wm);

    DataStream<DetectedWeightAction> detected =
        timed
            .keyBy(r -> r.getStoreId() + "|" + r.getShelfId() + "|" + r.getPositionId())
            .process(new WeightStabilityProcessFunction(cfg))
            .name("detect-weight-actions");

    DataStream<ShelfAction> actions =
        AsyncDataStream.unorderedWait(
                detected,
                new CatalogEnrichmentAsyncFunction(cfg),
                cfg.catalogTimeoutMs(),
                TimeUnit.MILLISECONDS,
                200)
            .name("catalog-enrich");

    SerializationSchema<ShelfAction> actionJson =
        a -> {
          try {
            return com.weightshelf.common.json.JsonMappers.defaultMapper().writeValueAsBytes(a);
          } catch (Exception e) {
            throw new RuntimeException(e);
          }
        };

    actions
        .sinkTo(
            KafkaSink.<ShelfAction>builder()
                .setBootstrapServers(cfg.bootstrapServers())
                .setRecordSerializer(
                    KafkaRecordSerializationSchema.<ShelfAction>builder()
                        .setTopic(cfg.actionsTopic())
                        .setKeySerializationSchema(
                            a ->
                                (a.getShelfId() != null ? a.getShelfId() : "unknown")
                                    .getBytes(StandardCharsets.UTF_8))
                        .setValueSerializationSchema(actionJson)
                        .build())
                .setDeliveryGuarantee(DeliveryGuarantee.AT_LEAST_ONCE)
                .build())
        .name("sink-actions");

    SerializationSchema<PositionState> stateJson =
        s -> {
          try {
            return com.weightshelf.common.json.JsonMappers.defaultMapper().writeValueAsBytes(s);
          } catch (Exception e) {
            throw new RuntimeException(e);
          }
        };

    actions
        .map(new ActionToPositionStateMap())
        .sinkTo(
            KafkaSink.<PositionState>builder()
                .setBootstrapServers(cfg.bootstrapServers())
                .setRecordSerializer(
                    KafkaRecordSerializationSchema.<PositionState>builder()
                        .setTopic(cfg.positionStateTopic())
                        .setKeySerializationSchema(
                            s ->
                                (s.getShelfId() != null ? s.getShelfId() : "unknown")
                                    .getBytes(StandardCharsets.UTF_8))
                        .setValueSerializationSchema(stateJson)
                        .build())
                .setDeliveryGuarantee(DeliveryGuarantee.AT_LEAST_ONCE)
                .build())
        .name("sink-position-state");

    env.execute("shelf-weight-actions");
  }

  private ShelfActionJob() {}
}
