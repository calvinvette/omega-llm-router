# Repository guidance

Use `make install quality` on Python 3.13 and `make docker-build smoke` to check the image. Use Node 26 for JavaScript tooling. Keep the Git hook read-only. Run `lefthook install` to opt in.

## Container boundaries

- Keep all published protocols behind external, operator-managed TLS. Bind unencrypted development listeners to loopback and preserve compatible private connections. Mount the complete chain and matching key read-only at runtime. Never package certificates, key material, identity settings, dotfiles or private skill contents.
- Keep state and credentials outside the checkout and build context. Never log prompts, provider error bodies, tokens, authorization headers or device codes.
- Avoid automatic cloud fallback. Keep the model allowlist, explicit cloud opt-in, UUID quotas and provider credential boundaries intact. Use disposable origins in tests.

## Checkpoint

Keep the [code atlas](docs/CODE_ATLAS.md), guides, Mermaid sources and renders, progress and changelog in sync. Validate the staged snapshot before publishing. A model listing proves entitlement only. Validate an inference request, a denied request and a restart.
