"""Provenance for new reviews; never fabricate identity for archived decisions."""
from datetime import datetime, timezone
from hashlib import sha256


def version_review(review: dict) -> dict:
    result = dict(review)
    kind = result.get('review_type', 'human')
    if kind not in {'human','agent_assisted'}:
        raise ValueError('Unknown review_type')
    prompt = result.get('review_prompt')
    model = result.get('reviewer_model')
    if kind == 'agent_assisted' and (not isinstance(model,str) or not model.strip()
                                    or not isinstance(prompt,str) or not prompt.strip()):
        raise ValueError('Agent-assisted reviews require actual reviewer_model and review_prompt')
    result.update(provenance_version=1, review_type=kind,
                  reviewer=result.get('reviewer') or ('human' if kind=='human' else 'agent'),
                  reviewer_model=model if kind=='agent_assisted' else None,
                  review_prompt_sha256=sha256(prompt.encode()).hexdigest() if isinstance(prompt,str) and prompt else None,
                  reviewed_at=datetime.now(timezone.utc).isoformat())
    return result
