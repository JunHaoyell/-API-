from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import numpy as np

SEED = 7
HIDDEN_SIZE = 8
EPOCHS = 6000
LEARNING_RATE = 0.08
L2 = 1e-4

TRAINING_ROWS = [
    ("i love this excellent lesson", 1),
    ("this is wonderful and helpful", 1),
    ("great clear useful feedback", 1),
    ("the tutor was kind and supportive", 1),
    ("i enjoyed this practice very much", 1),
    ("amazing explanation and good examples", 1),
    ("this result makes me happy", 1),
    ("the exercise was easy and useful", 1),
    ("excellent work i am satisfied", 1),
    ("good lesson and clear guidance", 1),
    ("fantastic helpful teacher", 1),
    ("pleasant useful experience", 1),
    ("clear answer and strong support", 1),
    ("very good and enjoyable", 1),
    ("excellent and friendly", 1),
    ("i hate this terrible lesson", 0),
    ("this is awful and confusing", 0),
    ("bad unclear useless feedback", 0),
    ("the tutor was rude and unhelpful", 0),
    ("i disliked this practice very much", 0),
    ("horrible explanation and poor examples", 0),
    ("this result makes me angry", 0),
    ("the exercise was difficult and useless", 0),
    ("terrible work i am disappointed", 0),
    ("bad lesson and confusing guidance", 0),
    ("awful unhelpful teacher", 0),
    ("painful useless experience", 0),
    ("confusing answer and weak support", 0),
    ("very bad and frustrating", 0),
    ("terrible and unfriendly", 0),
]

FROZEN_EVAL = [
    ("excellent helpful feedback", "positive"),
    ("i enjoyed the clear lesson", "positive"),
    ("good supportive tutor", "positive"),
    ("wonderful useful practice", "positive"),
    ("terrible confusing feedback", "negative"),
    ("i hated the bad lesson", "negative"),
    ("rude unhelpful tutor", "negative"),
    ("awful useless practice", "negative"),
]

TOKEN_PATTERN = r"[a-z']+"


def tokens(text: str) -> list[str]:
    return re.findall(TOKEN_PATTERN, text.lower())


def canonical(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def main() -> None:
    out = Path(__file__).resolve().parents[1] / "models" / "experiment-035"
    out.mkdir(parents=True, exist_ok=True)
    vocabulary = sorted({word for text, _ in TRAINING_ROWS for word in tokens(text)})
    index = {word: i for i, word in enumerate(vocabulary)}

    def vector(text: str) -> np.ndarray:
        x = np.zeros(len(vocabulary), dtype=np.float64)
        for word in set(tokens(text)):
            if word in index:
                x[index[word]] = 1.0
        return x

    x = np.stack([vector(text) for text, _ in TRAINING_ROWS])
    y = np.asarray([label for _, label in TRAINING_ROWS], dtype=np.int64)
    rng = np.random.default_rng(SEED)
    w1 = rng.normal(0.0, 0.12, (HIDDEN_SIZE, len(vocabulary)))
    b1 = np.zeros(HIDDEN_SIZE)
    w2 = rng.normal(0.0, 0.12, (2, HIDDEN_SIZE))
    b2 = np.zeros(2)

    for _ in range(EPOCHS):
        hidden = np.tanh(x @ w1.T + b1)
        logits = hidden @ w2.T + b2
        logits -= logits.max(axis=1, keepdims=True)
        probabilities = np.exp(logits)
        probabilities /= probabilities.sum(axis=1, keepdims=True)
        one_hot = np.eye(2)[y]
        dlogits = (probabilities - one_hot) / len(x)
        gw2 = dlogits.T @ hidden + L2 * w2
        gb2 = dlogits.sum(axis=0)
        dhidden = (dlogits @ w2) * (1.0 - hidden * hidden)
        gw1 = dhidden.T @ x + L2 * w1
        gb1 = dhidden.sum(axis=0)
        w1 -= LEARNING_RATE * gw1
        b1 -= LEARNING_RATE * gb1
        w2 -= LEARNING_RATE * gw2
        b2 -= LEARNING_RATE * gb2

    tokenizer = {
        "format": "vdnc.bow-tokenizer/v1",
        "lowercase": True,
        "token_pattern": TOKEN_PATTERN,
        "feature_mode": "binary_bow",
        "vocabulary": vocabulary,
    }
    model = {
        "format": "vdnc.mlp-text-classifier/v1",
        "architecture": "bag_of_words_mlp",
        "hidden_activation": "tanh",
        "input_size": len(vocabulary),
        "hidden_size": HIDDEN_SIZE,
        "labels": ["negative", "positive"],
        "weights": {
            "w1": np.round(w1, 12).tolist(),
            "b1": np.round(b1, 12).tolist(),
            "w2": np.round(w2, 12).tolist(),
            "b2": np.round(b2, 12).tolist(),
        },
    }
    training = {
        "format": "vdnc.exp035-training-set/v1",
        "seed": SEED,
        "epochs": EPOCHS,
        "learning_rate": LEARNING_RATE,
        "l2": L2,
        "rows": [{"text": text, "label": ["negative", "positive"][label]} for text, label in TRAINING_ROWS],
        "frozen_eval": [{"text": text, "label": label} for text, label in FROZEN_EVAL],
    }

    model_bytes = canonical(model)
    tokenizer_bytes = canonical(tokenizer)
    training_bytes = canonical(training)
    (out / "tiny-sentiment-mlp.json").write_bytes(model_bytes)
    (out / "tiny-sentiment-tokenizer.json").write_bytes(tokenizer_bytes)
    (out / "training-data.json").write_bytes(training_bytes)
    card = {
        "format": "vdnc.exp035-model-card/v1",
        "purpose": "small deterministic reference neural model for VNC-VM end-to-end execution",
        "not_for_quality_claims": True,
        "model_sha256": "sha256:" + hashlib.sha256(model_bytes).hexdigest(),
        "tokenizer_sha256": "sha256:" + hashlib.sha256(tokenizer_bytes).hexdigest(),
        "training_sha256": "sha256:" + hashlib.sha256(training_bytes).hexdigest(),
        "model_bytes": len(model_bytes),
        "tokenizer_bytes": len(tokenizer_bytes),
        "input_features": len(vocabulary),
        "hidden_units": HIDDEN_SIZE,
        "classes": ["negative", "positive"],
    }
    (out / "model-card.json").write_bytes(canonical(card))
    print(json.dumps(card, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
