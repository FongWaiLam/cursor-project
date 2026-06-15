package com.weightshelf.common.model;

import com.fasterxml.jackson.annotation.JsonAlias;
import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import java.util.ArrayList;
import java.util.List;

/**
 * Normalized snapshot published to {@code shelf.snapshots.raw}. The MQTT bridge wraps raw shelf
 * payloads into this shape (or accepts it if the device already sends a full envelope).
 */
@JsonIgnoreProperties(ignoreUnknown = true)
public class ShelfSnapshot {

  private String snapshotId;
  private String storeId;
  private String shelfId;
  private String zoneId;

  @JsonAlias({"deviceTs", "device_ts", "deviceTsEpochMillis"})
  private long deviceTsEpochMillis;

  private List<PositionWeight> positions = new ArrayList<>();

  public ShelfSnapshot() {}

  public String getSnapshotId() {
    return snapshotId;
  }

  public void setSnapshotId(String snapshotId) {
    this.snapshotId = snapshotId;
  }

  public String getStoreId() {
    return storeId;
  }

  public void setStoreId(String storeId) {
    this.storeId = storeId;
  }

  public String getShelfId() {
    return shelfId;
  }

  public void setShelfId(String shelfId) {
    this.shelfId = shelfId;
  }

  public String getZoneId() {
    return zoneId;
  }

  public void setZoneId(String zoneId) {
    this.zoneId = zoneId;
  }

  public long getDeviceTsEpochMillis() {
    return deviceTsEpochMillis;
  }

  public void setDeviceTsEpochMillis(long deviceTsEpochMillis) {
    this.deviceTsEpochMillis = deviceTsEpochMillis;
  }

  public List<PositionWeight> getPositions() {
    return positions;
  }

  public void setPositions(List<PositionWeight> positions) {
    this.positions = positions != null ? positions : new ArrayList<>();
  }
}
