# Model Providers

Milestone 7 introduces an extensible provider abstraction for agent execution.

## Goals

- Avoid coupling agent execution directly to one SDK.
- Support provider-specific validation and error mapping.
- Capture token usage consistently where available.
- Keep secrets out of responses and logs.

## Provider Interface

`app/services/model_providers.py` defines:

- `AgentProviderRequest`
- `AgentProviderResponse`
- `ModelProvider` protocol (`invoke`)
- `get_provider(provider_name)` factory

## OpenAI Provider

Initial supported provider: `openai`.

Configuration:

- `OPENAI_API_KEY` (required)
- `OPENAI_DEFAULT_MODEL` (fallback)

Execution properties:

- Timeout support (`timeout_seconds`)
- Temperature / max tokens support
- Error normalization to provider-safe messages
- Token usage extraction from response metadata when available

## Error Handling

- Missing credentials -> `ProviderNotConfiguredError`
- Unsupported provider -> `ProviderValidationError`
- Runtime SDK/network/provider failures -> `ModelProviderError`

The Agent execution service maps provider failures to safe API errors and persists failed execution records.

## Extending to New Providers

To add a new provider:

1. Implement `ModelProvider.invoke`.
2. Add provider selection branch in `get_provider`.
3. Add provider-specific config validation.
4. Add mock-based tests for success/failure/timeout paths.

No workflow executor changes are required if the provider implements the existing interface.

## Security

- API keys are loaded from environment settings.
- Secrets are never returned by API endpoints.
- Raw provider payloads are normalized before persistence/response use.
