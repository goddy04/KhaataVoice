# Feature Documentation Guide & Template

Every feature in KhaataVoice MUST have its own dedicated Markdown document in `docs/features/` created **before** implementation begins and updated **after** implementation and testing, in strict accordance with [`procedureToFollow.md`](../../procedureToFollow.md).

## Naming Convention

`F<NN>-<kebab-case-feature-name>.md` (matching the Feature ID in [`DEVELOPMENT_PROGRESS.md`](../../DEVELOPMENT_PROGRESS.md)).

## Mandatory Feature Document Template

```markdown
# F<NN>: <Feature Title>

- **Status:** Pending | In Progress | Implemented – Awaiting Approval | Completed – Approved
- **Master Prompt Mapping:** <Sections / Phases>
- **Dependencies:** <Feature IDs>

## 1. Objectives & Requirements
- ...

## 2. Expected Behaviour
- ...

## 3. Architectural & Component Changes
### Backend
- ...
### Frontend
- ...
### Database / Persistence
- ...
### External Integrations
- ...

## 4. Detailed Implementation Plan
- ...

## 5. Acceptance Criteria
- [ ] ...

## 6. Testing Plan & Verification Strategy
- Unit tests: ...
- Integration / API tests: ...
- Edge cases & failure scenarios: ...

## 7. Post-Implementation Record *(Updated after coding)*
### Files Created / Modified / Deleted
- ...
### Key Technical Decisions
- ...
### Impact on Existing Features
- ...
### Automated Test Results
- ...
### Known Limitations / Outstanding Issues
- ...
```
