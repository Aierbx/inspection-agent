# Docker deployment

- [x] Build a CPU image with Python dependencies and both RAG models. Reuse the local model cache for this deployment.
- [x] Mount runtime data and evaluation output, and initialize the SQLite and retrieval stores before FastAPI starts.
- [x] Run the application against the existing Langfuse network. Provide a separate Compose file for a fresh Langfuse deployment.
- [x] Verify the build, Compose startup, report flow and trace availability. Switch the local port and verify the running container.
