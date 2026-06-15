# Weight shelf pipeline (MQTT → Kafka → Flink)

Ingests full weight snapshots from MQTT, normalizes them to Kafka, runs a Flink job that detects **take** / **put_back** per slot using a rolling median and stability clustering (tuned for noisy scales), enriches with a catalog API (or mock), and publishes **`shelf.actions`** for POS/camera consumers plus optional **`shelf.position_state`**.

## Modules

| Module | Role |
|--------|------|
| `shelf-common` | Shared JSON models (`ShelfSnapshot`, `ShelfAction`, …). |
| `mqtt-bridge` | MQTT subscriber → Kafka topic `shelf.snapshots.raw`. |
| `flink-job` | Kafka source → detect actions → async catalog → Kafka sinks. |

## Prerequisites

- JDK 17+, Maven 3.9+
- Apache Flink 1.19.x on the machine or cluster where you submit the job (Flink JAR uses `provided` scope for `flink-streaming-java` / `flink-clients`; the shaded artifact bundles the Kafka connector and your code).

## Build

```powershell
$env:JAVA_HOME = "C:\Program Files\Java\jdk-17"   # adjust
mvn -DskipTests package
```

Outputs:

- `mqtt-bridge/target/mqtt-bridge-1.0.0-SNAPSHOT.jar` + `target/lib/*` (classpath deps)
- `flink-job/target/flink-job-1.0.0-SNAPSHOT.jar` (shaded connector + app)

## Local Kafka + MQTT (Docker)

```powershell
docker compose up -d
```

- Kafka API: `localhost:9092`
- MQTT: `localhost:1883`

Topics are auto-created on first produce (Redpanda default). Expected names:

- `shelf.snapshots.raw`
- `shelf.actions`
- `shelf.position_state`
- `shelf.snapshots.invalid`

## Run MQTT bridge

Environment variables or `--key=value` args (keys use dots; env uses `MQTT_BROKER`, `KAFKA_BOOTSTRAP_SERVERS`, etc. with underscores).

```powershell
java -cp "mqtt-bridge\target\mqtt-bridge-1.0.0-SNAPSHOT.jar;mqtt-bridge\target\lib\*" `
  com.weightshelf.bridge.MqttKafkaBridgeMain `
  --mqtt.broker=tcp://localhost:1883 `
  --mqtt.topic=shelf/weights `
  --kafka.bootstrap.servers=localhost:9092 `
  --kafka.topic.raw=shelf.snapshots.raw `
  --default.storeId=store-01 `
  --default.shelfId=S3
```

MQTT payload supported shapes:

1. **Full envelope** (preferred): JSON object with `snapshotId`, `storeId`, `shelfId`, `zoneId` (optional), `deviceTs` (epoch ms), `positions`: `[{"id":"S3_1_1","w":392}, ...]`
2. **Raw array** (bridge fills defaults): same array your device sends; bridge sets `deviceTs` to wall clock if absent.

## Run Flink job

Submit with your Flink installation (Flink libs must be on the classpath of `flink run`).

```powershell
flink run `
  -c com.weightshelf.flink.ShelfActionJob `
  flink-job\target\flink-job-1.0.0-SNAPSHOT.jar `
  --bootstrap.servers localhost:9092 `
  --catalog.mock true
```

### Main parameters

| Parameter | Default | Description |
|-----------|---------|-------------|
| `bootstrap.servers` | `localhost:9092` | Kafka bootstrap |
| `raw.topic` | `shelf.snapshots.raw` | Input snapshots |
| `actions.topic` | `shelf.actions` | Output for POS |
| `state.topic` | `shelf.position_state` | Latest stable weight / SKU per position |
| `invalid.topic` | `shelf.snapshots.invalid` | Unparseable payloads |
| `group.id` | `flink-shelf-actions` | Consumer group |
| `catalog.mock` | `true` | Use deterministic SKU/unit mock instead of HTTP |
| `catalog.base.url` | `http://localhost:8088/catalog` | Base URL when `catalog.mock=false` |
| `catalog.timeout.ms` | `2000` | HTTP timeout |
| `checkpoint.interval.ms` | `60000` | Checkpoint interval |
| `watermark.max.out.of.order.ms` | `2000` | Bounded lateness for device timestamps |
| `detection.*` | see `ShelfJobConfig` | Median window, stability, thresholds |

Env override: any `SHELF_BOOTSTRAP_SERVERS=host:9092` maps to `bootstrap.servers` (prefix `SHELF_`, underscores → dots).

## Catalog HTTP contract (when `catalog.mock=false`)

`GET {catalog.base.url}/positions/{urlEncodedPositionId}`

Response JSON:

```json
{"positionId":"S3_1_1","sku":"SKU-123","unitWeightGrams":120.0}
```

## `shelf.actions` JSON (POS / camera)

Includes `stableFromTsEpochMillis`, `stableToTsEpochMillis`, `eventTsEpochMillis`, `deltaWeightGrams`, `quantity`, `confidence`, optional `reason` (`uncertain_quantity`, `catalog_lookup_failed`, …), and optional `fromWeightGrams` / `toWeightGrams` for auditing.

POS backend (owned by your teammate) should consume this topic and correlate using **time window + shelf/zone**, as agreed.
