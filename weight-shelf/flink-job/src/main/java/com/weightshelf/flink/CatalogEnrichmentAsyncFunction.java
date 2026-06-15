package com.weightshelf.flink;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.weightshelf.common.json.JsonMappers;
import com.weightshelf.common.model.CatalogItem;
import com.weightshelf.common.model.DetectedWeightAction;
import com.weightshelf.common.model.ShelfAction;
import java.net.URI;
import java.net.URLEncoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.Collections;
import java.util.concurrent.CompletableFuture;
import org.apache.flink.configuration.Configuration;
import org.apache.flink.streaming.api.functions.async.ResultFuture;
import org.apache.flink.streaming.api.functions.async.RichAsyncFunction;

public class CatalogEnrichmentAsyncFunction extends RichAsyncFunction<DetectedWeightAction, ShelfAction> {

  private static final long serialVersionUID = 1L;

  private final ShelfJobConfig cfg;
  private transient HttpClient http;
  private transient ObjectMapper mapper;

  public CatalogEnrichmentAsyncFunction(ShelfJobConfig cfg) {
    this.cfg = cfg;
  }

  @Override
  public void open(Configuration parameters) throws Exception {
    super.open(parameters);
    this.http =
        HttpClient.newBuilder().connectTimeout(Duration.ofMillis(cfg.catalogTimeoutMs())).build();
    this.mapper = JsonMappers.defaultMapper();
  }

  @Override
  public void asyncInvoke(DetectedWeightAction in, ResultFuture<ShelfAction> resultFuture) {
    CompletableFuture<CatalogItem> catalogFuture =
        cfg.catalogMock()
            ? CompletableFuture.completedFuture(mockCatalog(in.getPositionId()))
            : fetchCatalog(in.getPositionId());

    catalogFuture.whenComplete(
        (item, err) -> {
          ShelfAction a = baseAction(in);
          try {
            if (err != null || item == null || item.getSku() == null || item.getSku().isBlank()) {
              a.setSku(null);
              a.setQuantity(null);
              a.setConfidence(0.0);
              a.setReason("catalog_lookup_failed");
              resultFuture.complete(Collections.singletonList(a));
              return;
            }
            a.setSku(item.getSku());
            double unit = item.getUnitWeightGrams();
            if (unit <= 0) {
              a.setQuantity(null);
              a.setConfidence(0.0);
              a.setReason("invalid_unit_weight");
              resultFuture.complete(Collections.singletonList(a));
              return;
            }
            double absDelta = Math.abs(in.getDeltaWeightGrams());
            int qty = (int) Math.round(absDelta / unit);
            if (qty <= 0) {
              qty = 1;
            }
            double expected = qty * unit;
            double tol = cfg.quantityToleranceGrams() * Math.max(1, qty);
            if (Math.abs(absDelta - expected) > tol) {
              a.setQuantity(qty);
              a.setConfidence(0.35);
              a.setReason("uncertain_quantity");
            } else {
              a.setQuantity(qty);
              a.setConfidence(0.92);
              a.setReason(null);
            }
            resultFuture.complete(Collections.singletonList(a));
          } catch (Exception e) {
            a.setSku(null);
            a.setQuantity(null);
            a.setConfidence(0.0);
            a.setReason("catalog_lookup_failed");
            resultFuture.complete(Collections.singletonList(a));
          }
        });
  }

  private ShelfAction baseAction(DetectedWeightAction in) {
    ShelfAction a = new ShelfAction();
    a.setActionId(in.getActionId());
    a.setStoreId(in.getStoreId());
    a.setShelfId(in.getShelfId());
    a.setZoneId(in.getZoneId());
    a.setPositionId(in.getPositionId());
    a.setDeltaWeightGrams(in.getDeltaWeightGrams());
    a.setStableFromTsEpochMillis(in.getStableFromTsEpochMillis());
    a.setStableToTsEpochMillis(in.getStableToTsEpochMillis());
    a.setEventTsEpochMillis(in.getEventTsEpochMillis());
    a.setProcessingTsEpochMillis(System.currentTimeMillis());
    a.setActionType(in.getActionType().name());
    a.setFromWeightGrams(in.getFromWeightGrams());
    a.setToWeightGrams(in.getToWeightGrams());
    return a;
  }

  private CompletableFuture<CatalogItem> fetchCatalog(String positionId) {
    try {
      String enc = URLEncoder.encode(positionId, StandardCharsets.UTF_8);
      String url = cfg.catalogBaseUrl().replaceAll("/+$", "") + "/positions/" + enc;
      HttpRequest req =
          HttpRequest.newBuilder(URI.create(url))
              .GET()
              .timeout(Duration.ofMillis(cfg.catalogTimeoutMs()))
              .build();
      return http
          .sendAsync(req, HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8))
          .thenApply(
              resp -> {
                if (resp.statusCode() / 100 != 2) {
                  return null;
                }
                try {
                  return mapper.readValue(resp.body(), CatalogItem.class);
                } catch (Exception e) {
                  return null;
                }
              });
    } catch (Exception e) {
      return CompletableFuture.completedFuture(null);
    }
  }

  /** Deterministic mock for local runs: SKU derived from position id; unit weight varies by hash. */
  private static CatalogItem mockCatalog(String positionId) {
    int h = Math.floorMod(positionId.hashCode(), 40);
    double unit = 40.0 + h;
    String sku = "MOCK-" + positionId.replaceAll("[^A-Za-z0-9_-]", "_");
    return new CatalogItem(positionId, sku, unit);
  }
}
