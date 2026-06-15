package com.weightshelf.bridge;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.weightshelf.common.json.JsonMappers;
import com.weightshelf.common.model.PositionWeight;
import com.weightshelf.common.model.ShelfSnapshot;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Properties;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicBoolean;
import org.apache.kafka.clients.producer.KafkaProducer;
import org.apache.kafka.clients.producer.ProducerConfig;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.apache.kafka.common.serialization.StringSerializer;
import org.eclipse.paho.client.mqttv3.IMqttDeliveryToken;
import org.eclipse.paho.client.mqttv3.MqttCallback;
import org.eclipse.paho.client.mqttv3.MqttClient;
import org.eclipse.paho.client.mqttv3.MqttConnectOptions;
import org.eclipse.paho.client.mqttv3.MqttMessage;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * Subscribes to MQTT weight snapshots and publishes normalized {@link ShelfSnapshot} JSON to
 * Kafka topic {@code shelf.snapshots.raw}.
 */
public final class MqttKafkaBridgeMain {

  private static final Logger LOG = LoggerFactory.getLogger(MqttKafkaBridgeMain.class);

  public static void main(String[] args) throws Exception {
    BridgeConfig cfg = BridgeConfig.fromEnvAndArgs(args);
    ObjectMapper mapper = JsonMappers.defaultMapper();

    Properties kafkaProps = new Properties();
    kafkaProps.put(ProducerConfig.BOOTSTRAP_SERVERS_CONFIG, cfg.kafkaBootstrapServers());
    kafkaProps.put(ProducerConfig.KEY_SERIALIZER_CLASS_CONFIG, StringSerializer.class.getName());
    kafkaProps.put(ProducerConfig.VALUE_SERIALIZER_CLASS_CONFIG, StringSerializer.class.getName());
    kafkaProps.put(ProducerConfig.ACKS_CONFIG, "all");
    kafkaProps.put(ProducerConfig.LINGER_MS_CONFIG, "5");
    kafkaProps.put(ProducerConfig.CLIENT_ID_CONFIG, "mqtt-kafka-bridge-" + UUID.randomUUID());

    AtomicBoolean running = new AtomicBoolean(true);
    Runtime.getRuntime().addShutdownHook(new Thread(() -> running.set(false)));

    try (KafkaProducer<String, String> producer = new KafkaProducer<>(kafkaProps)) {
      String clientId = "bridge-" + UUID.randomUUID().toString().substring(0, 8);
      MqttClient mqtt = new MqttClient(cfg.mqttBrokerUrl(), clientId);
      MqttConnectOptions opts = new MqttConnectOptions();
      opts.setAutomaticReconnect(true);
      opts.setCleanSession(true);
      if (cfg.mqttUsername() != null) {
        opts.setUserName(cfg.mqttUsername());
      }
      if (cfg.mqttPassword() != null) {
        opts.setPassword(cfg.mqttPassword().toCharArray());
      }
      mqtt.connect(opts);

      mqtt.setCallback(
          new MqttCallback() {
            @Override
            public void connectionLost(Throwable cause) {
              LOG.warn("MQTT connection lost", cause);
            }

            @Override
            public void messageArrived(String topic, MqttMessage message) {
              try {
                String payload = new String(message.getPayload(), StandardCharsets.UTF_8);
                ShelfSnapshot snap = parseSnapshot(mapper, payload, cfg);
                String json = mapper.writeValueAsString(snap);
                String key = snap.getShelfId() != null ? snap.getShelfId() : "unknown";
                producer.send(
                    new ProducerRecord<>(cfg.kafkaTopicRaw(), key, json),
                    (metadata, exception) -> {
                      if (exception != null) {
                        LOG.error("Kafka send failed", exception);
                      }
                    });
              } catch (Exception e) {
                LOG.error("Failed to process MQTT message", e);
              }
            }

            @Override
            public void deliveryComplete(IMqttDeliveryToken token) {}
          });

      mqtt.subscribe(cfg.mqttTopic());
      LOG.info(
          "Bridge running: mqtt={} topic={} -> kafka={} topic={}",
          cfg.mqttBrokerUrl(),
          cfg.mqttTopic(),
          cfg.kafkaBootstrapServers(),
          cfg.kafkaTopicRaw());

      while (running.get()) {
        Thread.sleep(500);
      }
      mqtt.disconnect();
    }
  }

  static ShelfSnapshot parseSnapshot(ObjectMapper mapper, String payload, BridgeConfig cfg)
      throws Exception {
    JsonNode root = mapper.readTree(payload);
    ShelfSnapshot snap = new ShelfSnapshot();

    if (root.isObject() && root.has("positions")) {
      ShelfSnapshot parsed = mapper.treeToValue(root, ShelfSnapshot.class);
      fillDefaults(parsed, cfg);
      return parsed;
    }

    if (root.isArray()) {
      List<PositionWeight> positions = new ArrayList<>();
      for (JsonNode n : root) {
        PositionWeight pw = mapper.treeToValue(n, PositionWeight.class);
        positions.add(pw);
      }
      snap.setPositions(positions);
      snap.setStoreId(cfg.defaultStoreId());
      snap.setShelfId(cfg.defaultShelfId());
      snap.setZoneId(cfg.defaultZoneId());
      snap.setDeviceTsEpochMillis(cfg.inferDeviceTs());
      snap.setSnapshotId(UUID.randomUUID().toString());
      return snap;
    }

    throw new IllegalArgumentException("Unsupported MQTT payload shape (expected object with positions or array)");
  }

  private static void fillDefaults(ShelfSnapshot s, BridgeConfig cfg) {
    if (s.getSnapshotId() == null || s.getSnapshotId().isBlank()) {
      s.setSnapshotId(UUID.randomUUID().toString());
    }
    if (s.getStoreId() == null || s.getStoreId().isBlank()) {
      s.setStoreId(cfg.defaultStoreId());
    }
    if (s.getShelfId() == null || s.getShelfId().isBlank()) {
      s.setShelfId(cfg.defaultShelfId());
    }
    if (s.getZoneId() == null || s.getZoneId().isBlank()) {
      s.setZoneId(cfg.defaultZoneId());
    }
    if (s.getDeviceTsEpochMillis() <= 0) {
      s.setDeviceTsEpochMillis(Instant.now().toEpochMilli());
    }
  }

  private MqttKafkaBridgeMain() {}
}
