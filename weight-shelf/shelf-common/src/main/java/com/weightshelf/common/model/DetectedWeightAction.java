package com.weightshelf.common.model;

import java.io.Serializable;

/** Emitted by stability detection before catalog enrichment. */
public class DetectedWeightAction implements Serializable {

  private static final long serialVersionUID = 1L;

  public enum ActionType {
    TAKE,
    PUT_BACK
  }

  private String actionId;
  private String storeId;
  private String shelfId;
  private String zoneId;
  private String positionId;
  private ActionType actionType;
  private double deltaWeightGrams;
  private double fromWeightGrams;
  private double toWeightGrams;
  private long stableFromTsEpochMillis;
  private long stableToTsEpochMillis;
  private long eventTsEpochMillis;
  private long processingTsEpochMillis;

  public DetectedWeightAction() {}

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

  public ActionType getActionType() {
    return actionType;
  }

  public void setActionType(ActionType actionType) {
    this.actionType = actionType;
  }

  public double getDeltaWeightGrams() {
    return deltaWeightGrams;
  }

  public void setDeltaWeightGrams(double deltaWeightGrams) {
    this.deltaWeightGrams = deltaWeightGrams;
  }

  public double getFromWeightGrams() {
    return fromWeightGrams;
  }

  public void setFromWeightGrams(double fromWeightGrams) {
    this.fromWeightGrams = fromWeightGrams;
  }

  public double getToWeightGrams() {
    return toWeightGrams;
  }

  public void setToWeightGrams(double toWeightGrams) {
    this.toWeightGrams = toWeightGrams;
  }

  public long getStableFromTsEpochMillis() {
    return stableFromTsEpochMillis;
  }

  public void setStableFromTsEpochMillis(long stableFromTsEpochMillis) {
    this.stableFromTsEpochMillis = stableFromTsEpochMillis;
  }

  public long getStableToTsEpochMillis() {
    return stableToTsEpochMillis;
  }

  public void setStableToTsEpochMillis(long stableToTsEpochMillis) {
    this.stableToTsEpochMillis = stableToTsEpochMillis;
  }

  public long getEventTsEpochMillis() {
    return eventTsEpochMillis;
  }

  public void setEventTsEpochMillis(long eventTsEpochMillis) {
    this.eventTsEpochMillis = eventTsEpochMillis;
  }

  public long getProcessingTsEpochMillis() {
    return processingTsEpochMillis;
  }

  public void setProcessingTsEpochMillis(long processingTsEpochMillis) {
    this.processingTsEpochMillis = processingTsEpochMillis;
  }
}
