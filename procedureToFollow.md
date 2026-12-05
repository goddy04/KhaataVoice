## Incremental, Feature-by-Feature Development Approach

Instead of developing the entire application in one go, break down the development into multiple smaller, manageable phases, following a feature-by-feature approach.

### For Each Feature

1. **Documentation:** Create a separate Markdown (`.md`) file for each feature in an accessible project directory. Document its requirements, implementation details, dependencies, expected behaviour, and acceptance criteria.
2. **Implementation:** Follow the documented plan and implement only one feature at a time. Do not begin implementing the next feature while the current one is awaiting review or approval.
3. **Implementation Summary:** Once a feature is implemented, provide a detailed summary covering:
   - What has been developed.
   - Files created or modified.
   - Important implementation decisions.
   - Dependencies or changes affecting other features.
4. **Testing Instructions:** Provide clear, step-by-step instructions for testing the implemented feature, including:
   - Prerequisites and setup requirements.
   - Exact steps to execute.
   - Expected results for each step.
   - Important edge cases to verify, where applicable.
5. **Approval Gate:** Once implementation and testing instructions are provided, stop and wait for my explicit approval. Do not proceed to the next feature until I have tested the current implementation and approved it.

### Important Instructions

- Do not start implementing multiple features simultaneously.
- Do not move to the next feature without my explicit approval.
- Maintain and update the respective Markdown files as development progresses.
- Maintain a central `DEVELOPMENT_PROGRESS.md` file to track all features and their statuses:
  - Pending
  - In Progress
  - Implemented – Awaiting Approval
  - Completed – Approved
- Mark a feature as completed only after receiving my approval.
- If any issues are identified during testing, address them before requesting approval again.
- Ensure that existing functionality is not broken by changes introduced in the current feature.
- Keep the implementation modular and ensure that each feature is independently testable wherever possible.
- If a feature has dependencies on another feature, identify and document them before implementation.

### Expected Workflow

For every feature, strictly follow this cycle:

**Document → Implement → Summarize → Provide Testing Instructions → Wait for Approval → Proceed to Next Feature**

The goal is to develop the application incrementally, ensuring that every feature is properly documented, implemented, tested, reviewed, and explicitly approved before moving forward.

**Strictly follow this workflow throughout the entire development lifecycle. Do not skip approval gates or independently decide to proceed to subsequent features.**