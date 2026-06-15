package com.weightshelf.common.model;

import com.fasterxml.jackson.annotation.JsonInclude;
import java.io.Serializable;

/** Final event for {@code shelf.actions} (POS / camera consumers). */
@JsonInclude(JsonInclude.Include.NON_NULL)
public class ShelfAction implements Serializable {

  private static final long serialVersionUID = 1L;

  private String actionId;
  private String storeId;
  private String shelfId;
  private String zoneId;
  private String positionId;
  private String sku;
  private String actionType;
  private Integer quantity;
  private Double deltaWeightGrams;
  private Long stableFromTsEpochMillis;
  private Long stableToTsEpochMillis;
  private Long eventTsEpochMillis;
  private Long processingTsEpochMillis;
  private Double confidence;
  private String reason;
  /** Stable weight before the action (optional; POS may ignore). */
  private Double fromWeightGrams;
  /** Stable weight after the action (optional; used for {@code shelf.position_state}). */
  private Double toWeightGrams;

  public ShelfAction() {}

  public String getActionId() {
    return actionId;
  }

  public void setActionId(String actionId) {
    this.actionId = actionId;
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

  public String getSku() {
    return sku;
  }

  public void setSku(String sku) {
    this.sku = sku;
  }

  public String getActionType() {
    return actionType;
  }

  public void setActionType(String actionType) {
    this.actionType = actionType;
  }

  public Integer getQuantity() {
    return quantity;
  }

  public void setQuantity(Integer quantity) {
    this.quantity = quantity;
  }

  public Double getDeltaWeightGrams() {
    return deltaWeightGrams;
  }

  public void setDeltaWeightGrams(Double deltaWeightGrams) {
    this.deltaWeightGrams = deltaWeightGrams;
  }

  public Long getStableFromTsEpochMillis() {
    return stableFromTsEpochMillis;
  }

  public void setStableFromTsEpochMillis(Long stableFromTsEpochMillis) {
    this.stableFromTsEpochMillis = stableFromTsEpochMillis;
  }

  public Long getStableToTsEpochMillis() {
    return stableToTsEpochMillis;
  }

  public void setStableToTsEpochMillis(Long stableToTsEpochMillis) {
    this.stableToTsEpochMillis = stableToTsEpochMillis;
  }

  public Long getEventTsEpochMillis() {
    return eventTsEpochMillis;
  }

  public void setEventTsEpochMillis(Long eventTsEpochMillis) {
    this.eventTsEpochMillis = eventTsEpochMillis;
  }

  public Long getProcessingTsEpochMillis() {
    return processingTsEpochMillis;
  }

  public void setProcessingTsEpochMillis(Long processingTsEpochMillis) {
    this.processingTsEpochMillis = processingTsEpochMillis;
  }

  public Double getConfidence() {
    return confidence;
  }

  public void setConfidence(Double confidence) {
    this.confidence = confidence;
  }

  public String getReason() {
    return reason;
  }

  public void setReason(String reason) {
    this.reason = reason;
  }

  public Double getFromWeightGrams() {
    return fromWeightGrams;
  }

  public void setFromWeightGrams(Double fromWeightGrams) {
    this.fromWeightGrams = fromWeightGrams;
  }

  public Double getToWeightGrams() {
    return toWeightGrams;
  }

  public void setToWeightGrams(Double toWeightGrams) {
    this.toWeightGrams = toWeightGrams;
  }
}
