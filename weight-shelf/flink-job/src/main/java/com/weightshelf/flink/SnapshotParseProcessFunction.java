package com.weightshelf.flink;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.weightshelf.common.json.JsonMappers;
import com.weightshelf.common.model.ShelfSnapshot;
import org.apache.flink.streaming.api.functions.ProcessFunction;
import org.apache.flink.util.Collector;
import org.apache.flink.util.OutputTag;

public class SnapshotParseProcessFunction extends ProcessFunction<String, ShelfSnapshot> {

  private static final long serialVersionUID = 1L;

  private final OutputTag<String> invalidTag;

  public SnapshotParseProcessFunction(OutputTag<String> invalidTag) {
    this.invalidTag = invalidTag;
  }

  private transient ObjectMapper mapper;

  @Override
  public void processElement(String value, Context ctx, Collector<ShelfSnapshot> out) throws Exception {
    if (mapper == null) {
      mapper = JsonMappers.defaultMapper();
    }
    if (value == null || value.isBlank()) {
      ctx.output(invalidTag, "(empty)");
      return;
    }
    try {
      ShelfSnapshot s = mapper.readValue(value, ShelfSnapshot.class);
      if (s.getPositions() == null || s.getPositions().isEmpty()) {
        ctx.output(invalidTag, value);
        return;
      }
      out.collect(s);
    } catch (Exception e) {
      ctx.output(invalidTag, value);
    }
  }
}
