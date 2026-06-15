package com.weightshelf.common.model;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;

@JsonIgnoreProperties(ignoreUnknown = true)
public class CatalogItem {

  private String positionId;
  private String sku;
  private double unitWeightGrams;

  public CatalogItem() {}

  public CatalogItem(String positionId, String sku, double unitWeightGrams) {
    this.positionId = positionId;
    this.sku = sku;
    this.unitWeightGrams = unitWeightGrams;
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

  public double getUnitWeightGrams() {
    return unitWeightGrams;
  }

  public void setUnitWeightGrams(double unitWeightGrams) {
    this.unitWeightGrams = unitWeightGrams;
  }
}
