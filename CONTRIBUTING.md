# Contributing

Thanks for helping out. Issues and pull requests are welcome.

## Setup

- Node 22+, pnpm (`corepack enable`), Rust (rustup), Python 3 for the engine.
- `pnpm install`, then `pnpm dev` for the web UI or `pnpm desktop` for the Tauri app.
- Engine: see [engine/README.md](engine/README.md). It needs a `GEMINI_API_KEY`. Never commit it;
  `.env*` is gitignored.

## Before you open a PR

- `pnpm build` passes.
- `cargo check --workspace` passes.
- Engine tests pass, from `engine/`: `python -X utf8 -m unittest discover -s tests -t .`.
- Keep changes focused, and describe how you tested them.

`lib/analysis/pipeline.ts` is a copy of `engine/contract/pipeline.ts`; change the engine's version
and copy it over.

## License

By contributing you agree your work is licensed under the [MIT License](LICENSE).
