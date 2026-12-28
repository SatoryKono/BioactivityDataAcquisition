# Changelog

## 1.1.16

- Require matching Run IDs on the selected-run response and the replay assessment.
- Reject contradictory readiness states and preserve the current selection on late responses.

## 1.0.0

- Update DOMPurify and serialize-javascript to address dependency security alerts.
- Derive loading and error visibility from the current selector-context URL.
- Ignore responses from cancelled requests before updating state or navigation.
