package com.weightshelf.flink;

import com.weightshelf.common.model.PositionState;
import com.weightshelf.common.model.ShelfAction;
import org.apache.flink.api.common.functions.MapFunction;

public class ActionToPositionStateMap implements MapFunction<ShelfAction, PositionState> {

  private static final long serialVersionUID = 1L;

  @Override
  public PositionState map(ShelfAction a) {
    PositionState p = new PositionState();
    p.setStoreId(a.getStoreId());
    p.setShelfId(a.getShelfId());
    p.setZoneId(a.getZoneId());
    p.setPositionId(a.getPositionId());
    p.setSku(a.getSku());
    p.setStableWeightGrams(a.getToWeightGrams());
    p.setStableTsEpochMillis(a.getStableToTsEpochMillis());
    return p;
  }
}
