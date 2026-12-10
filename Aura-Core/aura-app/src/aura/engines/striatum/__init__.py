"""Striatum: learned, LLM-free tool and skill selection (Phase 2, part 8)."""

from aura.engines.striatum.features import (
    ChannelDescriptor,
    FeatureVector,
    TurnContext,
    descriptor_for_tool,
    emotion_deviation_of,
    featurize,
    featurize_descriptor,
)

__all__ = [
    "ChannelDescriptor",
    "FeatureVector",
    "TurnContext",
    "descriptor_for_tool",
    "emotion_deviation_of",
    "featurize",
    "featurize_descriptor",
]
