package com.weightshelf.flink;

import java.util.HashMap;
import java.util.Map;
import org.apache.flink.api.java.utils.ParameterTool;

public record ShelfJobConfig(
    String bootstrapServers,
    String rawTopic,
    String actionsTopic,
    String positionStateTopic,
    String invalidTopic,
    String consumerGroupId,
    String catalogBaseUrl,
    boolean catalogMock,
    int catalogTimeoutMs,
    long checkpointIntervalMs,
    long watermarkMaxOutOfOrderMs,
    int medianWindow,
    int minReadings,
    int stableClusterCount,
    double clusterEpsilonGrams,
    double actionThresholdGrams,
    double quantityToleranceGrams,
    int maxReadingsBuffer) {

  public static ShelfJobConfig fromArgs(String[] args) {
    ParameterTool pt =
        ParameterTool.fromArgs(args).mergeWith(ParameterTool.fromMap(envToParams(System.getenv())));

    return new ShelfJobConfig(
        pt.get("bootstrap.servers", "localhost:9092"),
        pt.get("raw.topic", "shelf.snapshots.raw"),
        pt.get("actions.topic", "shelf.actions"),
        pt.get("state.topic", "shelf.position_state"),
        pt.get("invalid.topic", "shelf.snapshots.invalid"),
        pt.get("group.id", "flink-shelf-actions"),
        pt.get("catalog.base.url", "http://localhost:8088/catalog"),
        pt.getBoolean("catalog.mock", true),
        pt.getInt("catalog.timeout.ms", 2000),
        pt.getLong("checkpoint.interval.ms", 60_000L),
        pt.getLong("watermark.max.out.of.order.ms", 2_000L),
        pt.getInt("detection.median.window", 7),
        pt.getInt("detection.min.readings", 5),
        pt.getInt("detection.stable.cluster.count", 5),
        pt.getDouble("detection.cluster.epsilon.grams", 5.0),
        pt.getDouble("detection.action.threshold.grams", 12.0),
        pt.getDouble("detection.quantity.tolerance.grams", 8.0),
        pt.getInt("detection.max.readings.buffer", 25));
  }

  private static Map<String, String> envToParams(Map<String, String> env) {
    Map<String, String> m = new HashMap<>();
    for (Map.Entry<String, String> e : env.entrySet()) {
      String k = e.getKey();
      if (k.startsWith("SHELF_")) {
        String sub = k.substring("SHELF_".length()).toLowerCase().replace('_', '.');
        m.put(sub, e.getValue());
      }
    }
    return m;
  }
}
