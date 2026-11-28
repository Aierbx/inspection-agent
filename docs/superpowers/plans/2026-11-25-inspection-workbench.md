# Inspection Workbench Implementation Plan

**Goal** Serve a buildless HTML workbench with detection import, report generation, chat, and Langfuse observability.

- [x] Verify that the home page serves the workbench and observability configuration exposes no credentials.
- [x] Deliver task import, draft and citation viewing, disabled refinement controls, streamed and regular chat, and trace links. Add report tracing using the existing server-side Langfuse client.
- [x] Run all 44 unit tests, verify the workbench in a browser with representative API responses, and confirm that the live server discovers the configured Langfuse project.
