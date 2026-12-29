"""Manual public Binance market-stream recorder for Spot Radar v2 research.

Captures sequenced spot depth diffs + aggregate trades and, optionally, the
public USD-M force-order stream. No credentials, trading, persistence service,
scheduler, Telegram or automatic restart. Historical coverage begins only
when the user manually starts the recorder.
"""
from __future__ import annotations

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import websocket

ROOT = Path(__file__).resolve().parents[1]


class SequenceGap(RuntimeError):
    pass


class BinanceDepthBook:
    """In-memory Binance spot L2 book with update-id continuity checks."""

    def __init__(self) -> None:
        self.last_update_id: int | None = None
        self.bids: dict[float, float] = {}
        self.asks: dict[float, float] = {}
        self.synchronized = False

    def load_snapshot(self, snapshot: dict) -> None:
        last_id = snapshot.get("lastUpdateId")
        if last_id is None:
            raise ValueError("snapshot missing lastUpdateId")
        self.last_update_id = int(last_id)
        self.bids = {float(p): float(q) for p, q in snapshot.get("bids", []) if float(q) > 0}
        self.asks = {float(p): float(q) for p, q in snapshot.get("asks", []) if float(q) > 0}
        self.synchronized = True

    @staticmethod
    def _apply_side(side: dict[float, float], updates: list) -> None:
        for price, quantity in updates or []:
            p, q = float(price), float(quantity)
            if q == 0:
                side.pop(p, None)
            else:
                side[p] = q

    def apply_event(self, event: dict) -> str:
        if not self.synchronized or self.last_update_id is None:
            raise SequenceGap("book_has_no_snapshot")
        first = int(event["U"])
        final = int(event["u"])
        if final <= self.last_update_id:
            return "stale_ignored"
        expected = self.last_update_id + 1
        if first > expected or final < expected:
            raise SequenceGap(
                f"depth_sequence_gap expected={expected} event_range={first}-{final}"
            )
        previous_final = event.get("pu")
        if previous_final is not None and int(previous_final) != self.last_update_id:
            raise SequenceGap(
                f"previous_update_mismatch expected_pu={self.last_update_id} got={previous_final}"
            )
        self._apply_side(self.bids, event.get("b", []))
        self._apply_side(self.asks, event.get("a", []))
        self.last_update_id = final
        return "applied"

    def snapshot_payload(self) -> dict:
        return {
            "last_update_id": self.last_update_id,
            "bids": [[price, quantity] for price, quantity in sorted(self.bids.items(), reverse=True)],
            "asks": [[price, quantity] for price, quantity in sorted(self.asks.items())],
        }

    def best_levels(self) -> dict:
        bid = max(self.bids) if self.bids else None
        ask = min(self.asks) if self.asks else None
        return {
            "last_update_id": self.last_update_id,
            "best_bid": [bid, self.bids[bid]] if bid is not None else None,
            "best_ask": [ask, self.asks[ask]] if ask is not None else None,
            "bid_level_count": len(self.bids),
            "ask_level_count": len(self.asks),
        }


def compare_book_levels(before: dict, after: dict) -> dict:
    """Measure displayed depth additions/reductions; reductions are NOT labeled cancellations."""
    result = {}
    for side in ("bids", "asks"):
        old = {float(price): float(quantity) for price, quantity in before.get(side, [])}
        new = {float(price): float(quantity) for price, quantity in after.get(side, [])}
        changes = []
        added_qty = removed_qty = added_quote = removed_quote = 0.0
        for price in sorted(set(old) | set(new)):
            old_qty, new_qty = old.get(price, 0.0), new.get(price, 0.0)
            add = max(0.0, new_qty - old_qty)
            remove = max(0.0, old_qty - new_qty)
            if add or remove:
                changes.append({
                    "price": price,
                    "added_quantity": add,
                    "reduced_quantity": remove,
                    "added_quote": add * price,
                    "reduced_quote": remove * price,
                })
            added_qty += add
            removed_qty += remove
            added_quote += add * price
            removed_quote += remove * price
        result[side] = {
            "level_changes": changes,
            "added_quantity": added_qty,
            "reduced_quantity": removed_qty,
            "added_quote": added_quote,
            "reduced_quote": removed_quote,
        }
    result["interpretation_limit"] = "Displayed quantity reductions combine executions, cancellations and other venue effects; not a cancellation/fill label."
    return result


def normalize_depth_message(message: dict, symbol: str, received_ms: int | None = None) -> dict:
    data = message.get("data", message)
    return {
        "type": "spot_depth_diff",
        "venue": "binance",
        "symbol": symbol.upper(),
        "event_time_ms": int(data.get("E", 0)),
        "received_at_ms": int(received_ms if received_ms is not None else time.time() * 1000),
        "first_update_id": int(data["U"]),
        "final_update_id": int(data["u"]),
        "previous_final_update_id": int(data["pu"]) if data.get("pu") is not None else None,
        "bids": data.get("b", []),
        "asks": data.get("a", []),
    }


def normalize_agg_trade(message: dict, symbol: str, received_ms: int | None = None) -> dict:
    data = message.get("data", message)
    # Binance aggTrade m=True means buyer is maker, hence seller is aggressor.
    buyer_is_maker = data.get("m")
    if buyer_is_maker is True or str(buyer_is_maker).lower() == "true":
        aggressor = "sell"
    elif buyer_is_maker is False or str(buyer_is_maker).lower() == "false":
        aggressor = "buy"
    else:
        aggressor = None
    return {
        "type": "spot_agg_trade",
        "venue": "binance",
        "symbol": symbol.upper(),
        "event_time_ms": int(data.get("T", data.get("E", 0))),
        "received_at_ms": int(received_ms if received_ms is not None else time.time() * 1000),
        "trade_id": data.get("a"),
        "price": data.get("p"),
        "quantity": data.get("q"),
        "aggressor_side": aggressor,
        "buyer_is_maker": buyer_is_maker,
    }


def normalize_force_order(message: dict, received_ms: int | None = None) -> dict | None:
    data = message.get("data", message)
    order = data.get("o")
    if not isinstance(order, dict):
        return None
    try:
        quantity = float(order.get("q", 0))
        price = float(order.get("ap") or order.get("p") or 0)
    except (TypeError, ValueError):
        return None
    if quantity <= 0 or price <= 0:
        return None
    return {
        "type": "perpetual_force_order",
        "venue": "binance_usdm",
        "contract_id": order.get("s"),
        "event_time_ms": int(data.get("E", 0)),
        "trade_time_ms": int(order.get("T", data.get("E", 0))),
        "received_at_ms": int(received_ms if received_ms is not None else time.time() * 1000),
        "liquidation_order_side": order.get("S"),
        "position_side": "long_liquidated" if order.get("S") == "SELL" else "short_liquidated" if order.get("S") == "BUY" else "unknown",
        "average_price": price,
        "quantity": quantity,
        "notional": price * quantity,
        "status": order.get("X"),
    }


def fetch_spot_depth_snapshot(symbol: str, limit: int = 1000) -> dict:
    query = urllib.parse.urlencode({"symbol": symbol.upper(), "limit": limit})
    url = "https://api.binance.com/api/v3/depth?" + query
    request = urllib.request.Request(url, headers={"User-Agent": "SpotRadarResearch/2.0"})
    with urllib.request.urlopen(request, timeout=15) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if "lastUpdateId" not in payload:
        raise RuntimeError(f"Binance depth snapshot error: {payload}")
    return payload


def _write_jsonl(handle, record: dict) -> None:
    handle.write(json.dumps(record, separators=(",", ":"), default=str) + "\n")
    handle.flush()


def record_spot_stream(symbol: str, duration_seconds: int, output_path: Path) -> dict:
    pair = symbol.replace("/", "").replace("-", "").lower()
    streams = f"{pair}@depth@100ms/{pair}@aggTrade"
    url = "wss://stream.binance.com:9443/stream?streams=" + streams
    book = BinanceDepthBook()
    started = time.time()
    counts = {
        "depth_events": 0, "trade_events": 0, "stale_depth_events": 0,
        "sequence_gaps": 0, "resnapshots": 0, "connects": 0,
        "disconnects": 0, "invalid_messages": 0,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("a", encoding="utf-8") as handle:
        while time.time() - started < duration_seconds:
            ws = None
            try:
                ws = websocket.create_connection(url, timeout=10, enable_multithread=True)
                ws.settimeout(1)
                counts["connects"] += 1
                # Connect first, then fetch snapshot so diffs can queue in the socket.
                book.load_snapshot(fetch_spot_depth_snapshot(pair))
                _write_jsonl(handle, {
                    "type": "spot_depth_snapshot" if counts["resnapshots"] == 0 and counts["connects"] == 1 else "spot_depth_resnapshot",
                    "venue": "binance",
                    "symbol": symbol,
                    "received_at_ms": int(time.time() * 1000),
                    "snapshot": book.snapshot_payload(),
                    "book_summary": book.best_levels(),
                    "reason": "initial_snapshot" if counts["connects"] == 1 else "websocket_reconnect",
                })
                while time.time() - started < duration_seconds:
                    try:
                        raw = ws.recv()
                    except websocket.WebSocketTimeoutException:
                        continue
                    if not raw:
                        continue
                    received = int(time.time() * 1000)
                    try:
                        message = json.loads(raw)
                    except (TypeError, json.JSONDecodeError) as exc:
                        counts["invalid_messages"] += 1
                        _write_jsonl(handle, {
                            "type": "invalid_stream_message",
                            "venue": "binance",
                            "symbol": symbol,
                            "received_at_ms": received,
                            "error": str(exc),
                        })
                        continue
                    stream_name = message.get("stream", "")
                    data = message.get("data", {})
                    if "@aggTrade" in stream_name:
                        trade = normalize_agg_trade(message, symbol, received)
                        _write_jsonl(handle, trade)
                        counts["trade_events"] += 1
                        continue
                    if "@depth" in stream_name:
                        record = normalize_depth_message(message, symbol, received)
                        before_book = book.snapshot_payload()
                        try:
                            state = book.apply_event(data)
                        except SequenceGap as exc:
                            counts["sequence_gaps"] += 1
                            _write_jsonl(handle, {
                                "type": "depth_sequence_gap",
                                "venue": "binance",
                                "symbol": symbol,
                                "received_at_ms": received,
                                "reason": str(exc),
                                "last_good_update_id": book.last_update_id,
                                "event_first_update_id": data.get("U"),
                                "event_final_update_id": data.get("u"),
                            })
                            book.load_snapshot(fetch_spot_depth_snapshot(pair))
                            counts["resnapshots"] += 1
                            _write_jsonl(handle, {
                                "type": "spot_depth_resnapshot",
                                "venue": "binance",
                                "symbol": symbol,
                                "received_at_ms": int(time.time() * 1000),
                                "snapshot": book.snapshot_payload(),
                                "book_summary": book.best_levels(),
                                "reason": "sequence_gap",
                            })
                            continue
                        record["book_state"] = state
                        if state == "stale_ignored":
                            counts["stale_depth_events"] += 1
                        else:
                            after_book = book.snapshot_payload()
                            record["book_change_metrics"] = compare_book_levels(before_book, after_book)
                            record["book_after_update"] = book.best_levels()
                        _write_jsonl(handle, record)
                        counts["depth_events"] += 1
            except KeyboardInterrupt:
                raise
            except Exception as exc:
                counts["disconnects"] += 1
                _write_jsonl(handle, {
                    "type": "stream_disconnect_or_capture_error",
                    "venue": "binance",
                    "symbol": symbol,
                    "received_at_ms": int(time.time() * 1000),
                    "error": str(exc),
                    "last_good_update_id": book.last_update_id,
                })
                remaining = duration_seconds - (time.time() - started)
                if remaining > 0:
                    time.sleep(min(2.0, remaining))
            finally:
                if ws is not None:
                    try:
                        ws.close()
                    except Exception:
                        pass
    return {"symbol": symbol, "duration_seconds": int(time.time() - started), **counts, "output": str(output_path)}


def record_liquidations(symbol: str, duration_seconds: int, output_path: Path) -> dict:
    pair = symbol.replace("/", "").replace("-", "").lower()
    url = f"wss://fstream.binance.com/ws/{pair}@forceOrder"
    started = time.time()
    count = 0
    connects = 0
    disconnects = 0
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("a", encoding="utf-8") as handle:
        while time.time() - started < duration_seconds:
            ws = None
            try:
                ws = websocket.create_connection(url, timeout=10, enable_multithread=True)
                ws.settimeout(1)
                connects += 1
                while time.time() - started < duration_seconds:
                    try:
                        raw = ws.recv()
                    except websocket.WebSocketTimeoutException:
                        continue
                    if not raw:
                        continue
                    event = normalize_force_order(json.loads(raw))
                    if event is not None:
                        _write_jsonl(handle, event)
                        count += 1
            except KeyboardInterrupt:
                raise
            except Exception as exc:
                disconnects += 1
                _write_jsonl(handle, {
                    "type": "liquidation_stream_disconnect_or_capture_error",
                    "venue": "binance_usdm",
                    "contract_id": symbol,
                    "received_at_ms": int(time.time() * 1000),
                    "error": str(exc),
                })
                remaining = duration_seconds - (time.time() - started)
                if remaining > 0:
                    time.sleep(min(2.0, remaining))
            finally:
                if ws is not None:
                    try:
                        ws.close()
                    except Exception:
                        pass
    return {
        "contract": symbol,
        "duration_seconds": int(time.time() - started),
        "force_order_events": count,
        "connects": connects,
        "disconnects": disconnects,
        "output": str(output_path),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Manual public Binance depth/trade/liquidation stream recorder")
    parser.add_argument("--symbol", required=True, help="Exact Binance symbol, e.g. BTCUSDT")
    parser.add_argument("--duration-seconds", type=int, default=900)
    parser.add_argument("--output-dir", default="data/spot_radar_v2_streams")
    parser.add_argument("--include-liquidations", action="store_true", help="Also record the matching Binance USD-M forceOrder stream")
    args = parser.parse_args()
    if args.duration_seconds < 10:
        parser.error("--duration-seconds must be at least 10")
    out = ROOT / args.output_dir
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    spot_path = out / f"{args.symbol}_spot_stream_{stamp}.jsonl"
    result = {"mode": "manual_public_stream_research_only"}
    if args.include_liquidations:
        liquidation_path = out / f"{args.symbol}_usdm_force_orders_{stamp}.jsonl"
        with ThreadPoolExecutor(max_workers=2) as pool:
            spot_future = pool.submit(record_spot_stream, args.symbol, args.duration_seconds, spot_path)
            liquidation_future = pool.submit(record_liquidations, args.symbol, args.duration_seconds, liquidation_path)
            result["spot"] = spot_future.result()
            result["liquidations"] = liquidation_future.result()
    else:
        result["spot"] = record_spot_stream(args.symbol, args.duration_seconds, spot_path)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
