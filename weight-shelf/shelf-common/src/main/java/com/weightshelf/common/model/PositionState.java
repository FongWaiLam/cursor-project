package com.weightshelf.common.model;

import com.fasterxml.jackson.annotation.JsonInclude;
import java.io.Serializable;

/** Latest stable weight per position for {@code shelf.position_state}. */
@JsonInclude(JsonInclude.Include.NON_NULL)
public class PositionState implements Serializable {

  private static final long serialVersionUID = 1L;

  private String storeId;
  private String shelfId;
  private String zoneId;
  private String positionId;
  private Double stableWeightGrams;
  private Long stableTsEpochMillis;
  private String sku;

  public PositionState() {}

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

  public Double getStableWeightGrams() {
    return stableWeightGrams;
  }

  public void setStableWeightGrams(Double stableWeightGrams) {
    this.stableWeightGrams = stableWeightGrams;
  }

  public Long getStableTsEpochMillis() {
    return stableTsEpochMillis;
  }

  public void setStableTsEpochMillis(Long stableTsEpochMillis) {
    this.stableTsEpochMillis = stableTsEpochMillis;
  }

  public String getSku() {
    return sku;
  }

  public void setSku(String sku) {
    this.sku = sku;
  }
}
