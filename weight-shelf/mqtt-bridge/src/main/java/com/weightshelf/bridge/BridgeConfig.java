package com.weightshelf.bridge;

import java.time.Instant;
import java.util.HashMap;
import java.util.Map;

public record BridgeConfig(
    String mqttBrokerUrl,
    String mqttTopic,
    String mqttUsername,
    String mqttPassword,
    String kafkaBootstrapServers,
    String kafkaTopicRaw,
    String defaultStoreId,
    String defaultShelfId,
    String defaultZoneId) {

  long inferDeviceTs() {
    return Instant.now().toEpochMilli();
  }

  static BridgeConfig fromEnvAndArgs(String[] args) {
    Map<String, String> m = new HashMap<>();
    for (String a : args) {
      if (a.startsWith("--") && a.contains("=")) {
        int i = a.indexOf('=');
        m.put(a.substring(2, i).trim(), a.substring(i + 1).trim());
      }
    }
    java.util.function.Function<String, String> get =
        key -> {
          String v = m.get(key);
          if (v != null) return v;
          return System.getenv(envKey(key));
        };
    return new BridgeConfig(
        firstNonBlank(get.apply("mqtt.broker"), "tcp://localhost:1883"),
        firstNonBlank(get.apply("mqtt.topic"), "shelf/weights"),
        blankToNull(get.apply("mqtt.username")),
        blankToNull(get.apply("mqtt.password")),
        firstNonBlank(get.apply("kafka.bootstrap.servers"), "localhost:9092"),
        firstNonBlank(get.apply("kafka.topic.raw"), "shelf.snapshots.raw"),
        firstNonBlank(get.apply("default.storeId"), "store-01"),
        firstNonBlank(get.apply("default.shelfId"), "S3"),
        blankToNull(get.apply("default.zoneId")));
  }

  private static String envKey(String k) {
    return k.toUpperCase().replace('.', '_');
  }

  private static String firstNonBlank(String a, String b) {
    if (a != null && !a.isBlank()) return a;
    return b;
  }

  private static String blankToNull(String s) {
    if (s == null || s.isBlank()) return null;
    return s;
  }
}
