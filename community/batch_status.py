"""Read-only: lists the most recent Claude batches and their progress."""
import json, os
from anthropic import Anthropic

c = Anthropic()
rows = []
for b in c.messages.batches.list(limit=5):
    rows.append({"id": b.id, "status": b.processing_status, "created_at": str(b.created_at),
                 "ended_at": str(b.ended_at), "counts": b.request_counts.model_dump()})
os.makedirs("data", exist_ok=True)
with open("data/batch_status.json", "w") as f:
    json.dump(rows, f, indent=1)
print(json.dumps(rows, indent=1))
