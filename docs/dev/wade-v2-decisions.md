# WADE v2 implementation decisions

Use the [specification](wade-v2-spec.md) for product behavior and the [delivery map](wade-v2-delivery.md) for dependencies. Record choices here when the implementation needs a trade-off the spec leaves open.

## Integration and release

Develop each change on a task branch off `wade-v2`. Run the same CI and title checks for PRs to either `main` or `wade-v2`. Keep push checks and release preparation on `main` so intermediate changes cannot start a release. Remove the temporary PR filters in the final integration PR.

Use a separate checkout with its own locked environment. This lets us test an unfinished CLI without changing the developer's installed command, hooks or project configuration.

Keep the delivery IDs in PR descriptions. Group related changes when one observable workflow exercises them together. Each PR should be independently testable against the integration branch.
