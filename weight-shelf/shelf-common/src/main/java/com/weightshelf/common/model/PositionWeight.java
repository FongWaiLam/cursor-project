package com.weightshelf.common.model;

import com.fasterxml.jackson.annotation.JsonAlias;
import com.fasterxml.jackson.annotation.JsonIgnoreProperties;

@JsonIgnoreProperties(ignoreUnknown = true)
public class PositionWeight {

  private String id;

  @JsonAlias("w")
  private double weightGrams;

  public PositionWeight() {}

  public PositionWeight(String id, double weightGrams) {
    this.id = id;
    this.weightGrams = weightGrams;
  }

  public String getId() {
    return id;
  }

  public void setId(String id) {
    this.id = id;
  }

  public double getWeightGrams() {
    return weightGrams;
  }

  public void setWeightGrams(double weightGrams) {
    this.weightGrams = weightGrams;
  }
}
