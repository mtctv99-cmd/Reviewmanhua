from __future__ import annotations
import logging
import time
from typing import Any
from dataclasses import dataclass, field

_logger = logging.getLogger("MKStudio.HybridPipeline.Telemetry")

@dataclass
class StageTiming:
    stage: str
    total_ms: float = 0.0
    count: int = 0
    
    @property
    def avg_ms(self) -> float:
        return self.total_ms / self.count if self.count > 0 else 0.0

class TelemetryCollector:
    def __init__(self):
        self.stage_timings: dict[str, StageTiming] = {}
        self.token_usage = {"input": 0, "output": 0}
        self.validation_results: list[dict[str, Any]] = []
        self.cache_stats = {"hits": 0, "misses": 0}
        self.start_time = time.time()
    
    def record_stage_timing(self, stage: str, duration_ms: float, metadata: dict[str, Any] | None = None) -> None:
        if stage not in self.stage_timings:
            self.stage_timings[stage] = StageTiming(stage=stage)
        self.stage_timings[stage].total_ms += duration_ms
        self.stage_timings[stage].count += 1
        _logger.debug(f"Stage {stage}: {duration_ms:.0f}ms")
    
    def record_token_usage(self, stage: str, input_tokens: int, output_tokens: int) -> None:
        self.token_usage["input"] += input_tokens
        self.token_usage["output"] += output_tokens
        _logger.debug(f"Tokens {stage}: in={input_tokens}, out={output_tokens}")
    
    def record_validation_result(self, frame_index: int, valid: bool, hard_failures: list[str], soft_failures: list[str]) -> None:
        self.validation_results.append({
            "frame_index": frame_index,
            "valid": valid,
            "hard_failures": hard_failures,
            "soft_failures": soft_failures,
        })
    
    def record_cache_hit(self) -> None:
        self.cache_stats["hits"] += 1
    
    def record_cache_miss(self) -> None:
        self.cache_stats["misses"] += 1
    
    def get_summary(self) -> dict[str, Any]:
        total_frames = len(self.validation_results)
        valid_frames = sum(1 for r in self.validation_results if r["valid"])
        hard_failures = sum(len(r["hard_failures"]) for r in self.validation_results)
        soft_failures = sum(len(r["soft_failures"]) for r in self.validation_results)
        
        total_tokens = self.token_usage["input"] + self.token_usage["output"]
        cost_usd = (self.token_usage["input"] * 0.000001 + self.token_usage["output"] * 0.000003)
        
        cache_total = self.cache_stats["hits"] + self.cache_stats["misses"]
        cache_hit_rate = self.cache_stats["hits"] / cache_total if cache_total > 0 else 0.0
        
        return {
            "stage_timings": {
                stage: {"avg_ms": timing.avg_ms, "total_ms": timing.total_ms, "count": timing.count}
                for stage, timing in self.stage_timings.items()
            },
            "token_usage": {
                "total_input": self.token_usage["input"],
                "total_output": self.token_usage["output"],
                "total": total_tokens,
                "cost_usd": round(cost_usd, 4),
            },
            "validation_stats": {
                "total_frames": total_frames,
                "valid_frames": valid_frames,
                "pass_rate": round(valid_frames / total_frames, 2) if total_frames > 0 else 0.0,
                "hard_rule_failures": hard_failures,
                "soft_rule_failures": soft_failures,
            },
            "cache_stats": {
                "vision_cache_hits": self.cache_stats["hits"],
                "vision_cache_misses": self.cache_stats["misses"],
                "cache_hit_rate": round(cache_hit_rate, 2),
            },
            "total_time_ms": (time.time() - self.start_time) * 1000,
        }
