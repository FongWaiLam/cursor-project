package com.weightshelf.common.model;

import java.io.Serializable;

/** One weight reading for a single slot after snapshot expansion. */
public class PositionReading implements Serializable {

  private static final long serialVersionUID = 1L;

  private String storeId;
  private String shelfId;
  private String zoneId;
  private String positionId;
  private double weightGrams;
  private long deviceTsEpochMillis;
  private String snapshotId;
  private long ingestionTsEpochMillis;

  public PositionReading() {}

  public PositionReading(
      String storeId,
      String shelfId,
      String zoneId,
      String positionId,
      double weightGrams,
      long deviceTsEpochMillis,
      String snapshotId,
      long ingestionTsEpochMillis) {
    this.storeId = storeId;
    this.shelfId = shelfId;
    this.zoneId = zoneId;
    this.positionId = positionId;
    this.weightGrams = weightGrams;
    this.deviceTsEpochMillis = deviceTsEpochMillis;
    this.snapshotId = snapshotId;
    this.ingestionTsEpochMillis = ingestionTsEpochMillis;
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

  public String getPositionId() {
    return positionId;
  }

  public void setPositionId(String positionId) {
    this.positionId = positionId;
  }

  public double getWeightGrams() {
    return weightGrams;
  }

  public void setWeightGrams(double weightGrams) {
    this.weightGrams = weightGrams;
  }

  public long getDeviceTsEpochMillis() {
    return deviceTsEpochMillis;
  }

  public void setDeviceTsEpochMillis(long deviceTsEpochMillis) {
    this.deviceTsEpochMillis = deviceTsEpochMillis;
  }

  public String getSnapshotId() {
    return snapshotId;
  }

  public void setSnapshotId(String snapshotId) {
    this.snapshotId = snapshotId;
  }

  public long getIngestionTsEpochMillis() {
    return ingestionTsEpochMillis;
  }

  public void setIngestionTsEpochMillis(long ingestionTsEpochMillis) {
    this.ingestionTsEpochMillis = ingestionTsEpochMillis;
  }
}
