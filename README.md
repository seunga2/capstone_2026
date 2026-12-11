# Capstone 2026 model assets

Extracted model files for the capstone deployment repository. The ZIP archives themselves are not stored here.

## Real-time queue model

- `realtime_queue/runtime/models/yolo11n.pt`
- `realtime_queue/runtime/models/yolo11s.pt`
- `realtime_queue/runtime/models/queue_membership.experimental.json`
- `realtime_queue/runtime/models/queue_membership.robust.experimental.json`

## Admin dashboard models

- `realtime_queue/admin_portal/models/yolo11n.pt`
- `realtime_queue/admin_portal/models/combination_model_a.joblib`
- `realtime_queue/admin_portal/models/combination_model_b.joblib`
- Large trained artifact: [`best_model.joblib`](https://github.com/seunga2/capstone_2026/releases/download/model-artifacts-2026-12/best_model.joblib), attached to release `model-artifacts-2026-12`.

The 74 MB artifact is a release asset because GitHub's browser uploader rejects repository files over 25 MB. Video and Excel files are excluded, along with local environments and caches.
