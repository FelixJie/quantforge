"""Stock analysis utilities (momentum / buy-sell point / main-force behavior)."""

from quantforge.analysis.momentum import MomentumConfig, compute_momentum
from quantforge.analysis.mainforce import (
    MainForceConfig, detect_discharge, SupportConfig, detect_support,
    AccumulationConfig, detect_accumulation, ControlConfig, detect_control,
    compose_intent,
)
from quantforge.analysis.darkflow import DarkFlowConfig, detect_darkflow

__all__ = [
    "MomentumConfig", "compute_momentum",
    "MainForceConfig", "detect_discharge",
    "SupportConfig", "detect_support",
    "AccumulationConfig", "detect_accumulation",
    "ControlConfig", "detect_control",
    "compose_intent",
    "DarkFlowConfig", "detect_darkflow",
]
