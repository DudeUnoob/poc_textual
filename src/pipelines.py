"""Vision extraction pipelines and the run-model naming that selects them.

A run's model string names both the pipeline and the catalog model:

- ``@catalog/model``         default structured pipeline (``portkey_extract``):
                             one image call returns JSON rows with confidence.
- ``pearl:@catalog/model``   Transcription Pearl pipeline (``pearl_extract``):
                             Pearl's HTR pass, Pearl's correction pass, then a
                             text-only structuring step. No model confidence.

Keeping the pipeline in the model string means caches, run history, review
queues and audits stay distinct per (pipeline, model) without schema changes.
Always use these helpers instead of ``model.startswith('@')``: a Pearl model
starts with ``pearl:`` but is still a Portkey catalog model.
"""
from __future__ import annotations
import os

DEFAULT = 'default'
PEARL = 'pearl'
PEARL_PREFIX = 'pearl:'

PIPELINES = {
    DEFAULT: {
        'label': 'Default structured pipeline',
        'short': 'Default',
        'description': 'One image call returns structured rows with per-field confidence.',
    },
    PEARL: {
        'label': 'Transcription Pearl pipeline',
        'short': 'Transcription Pearl',
        'description': ('Pearl 1.0 beta prompts: transcribe, correct against the image, then map the '
                        'text to fields without the image. No model confidence; every field needs review.'),
    },
}


def split(model: str) -> tuple[str, str]:
    """Return (pipeline, base model) for a run model string."""
    if model.startswith(PEARL_PREFIX):
        return PEARL, model[len(PEARL_PREFIX):]
    return DEFAULT, model


def compose(pipeline: str, base_model: str) -> str:
    if pipeline not in PIPELINES:
        raise ValueError(f'Unknown extraction pipeline: {pipeline!r}')
    if base_model.startswith(PEARL_PREFIX):
        raise ValueError('Base model must not already carry a pipeline prefix')
    return PEARL_PREFIX + base_model if pipeline == PEARL else base_model


def is_catalog_model(model: str) -> bool:
    """True for Portkey catalog models under any pipeline (not legacy Gemini)."""
    return split(model)[1].startswith('@')


def label(model: str | None) -> str:
    if not model:
        return ''
    pipeline, base = split(model)
    name = base.split('/', 1)[1] if base.startswith('@') and '/' in base else base
    return f'{PIPELINES[pipeline]["short"]} · {name}'


def default_pipeline() -> str:
    """The pipeline the workbench and CLI preselect (``CENSUS_PIPELINE``)."""
    value = os.environ.get('CENSUS_PIPELINE', DEFAULT).strip().lower() or DEFAULT
    if value not in PIPELINES:
        raise ValueError('CENSUS_PIPELINE must be "default" or "pearl"')
    return value


def selection(choice: str) -> list[str]:
    """Pipelines for a UI/CLI choice: one pipeline name or ``both``."""
    if choice == 'both':
        return [DEFAULT, PEARL]
    if choice not in PIPELINES:
        raise ValueError('Choose the default pipeline, Transcription Pearl, or both')
    return [choice]
