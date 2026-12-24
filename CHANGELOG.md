# Changelog

All notable changes to CodeKB are recorded in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
CodeKB is versioned as a single unit: one version covers the backend, frontend, and
infrastructure together.

## [Unreleased]

<!-- Add entries here as changes merge to main. Group them under the headings
     below (omit any that are empty). On release, rename this section to the new
     version with a date and start a fresh Unreleased section. -->

### Added

- CodeKB can send its model calls through an AI gateway that accepts Bedrock's
  API, with `AWS_ENDPOINT_URL_BEDROCK_RUNTIME` and `AWS_BEARER_TOKEN_BEDROCK`. The
  CDK deployment takes `CODEKB_AI_GATEWAY_URL` and
  `CODEKB_AI_GATEWAY_KEY_SECRET_ARN`. See "AI gateway" in
  `docs/configuration.md`. If you already call a gateway over `http` with a key,
  move it to `https`: CodeKB now refuses to start otherwise.

### Fixed
- `infra/cli/setup_aws.sh` signs its Bedrock calls with your AWS credentials even
  when `.env` or the shell sets `AWS_BEARER_TOKEN_BEDROCK`.
- Upgraded `fastapi` to 0.168.3 to address
  [GHSA-f56c-v883-vx8r](https://github.com/fastapi/fastapi/security/advisories/GHSA-f56c-v883-vx8r),
  a denial of service through quadratic processing of request parameters.

## [1.2.1] - 2026-12-13

### Added

- C# 14 extension blocks (`extension(Order o) { ... }` and the static form
  `extension(Order) { ... }`). Their methods and properties were missing from
  the index, and two `extension#<hash>` constructors appeared instead. Block
  members are now indexed under their static class, methods are marked as
  extension methods, and calls to them (`order.ToDto()`, `Order.Create()`) are
  linked by the block's receiver type, like classic `this`-parameter extension
  methods. Reads of extension properties (`order.IsBig`) get no call edge, as
  with other property reads.
- Korean UI (`ko`) in the language switcher, and Korean as an output language
  for generated descriptions and the Space Overview.
- `CODEKB_BUSINESS_RELEVANCE_ENABLED` (default `true`) turns off business
  relevance for the whole deployment. When `false`, the "Omit low business
  relevance" option on Create space is greyed out with a tooltip saying it's
  disabled on this instance, the API refuses to create a space with it (HTTP
  403), spaces that already have it are refreshed without scoring so every
  changed function is described, and the startup check skips the business
  context model.
- `CODEKB_AGENT_HOPPER_ENABLED` (default `true`) turns off Agent Hopper, the
  web chat, for the whole deployment, in both chat and impact analysis modes.
  When `false`, Agent Hopper is greyed out in the navigation and on its page,
  with a tooltip saying it's disabled on this instance, the chat endpoints
  return HTTP 403, and the startup check skips the chat model. MCP tools and
  Space Overview generation are unaffected.
- Summarization and first indexing log their figures as structured attributes,
  so a log backend can filter and add them up, as refresh already does:
  - `summarize.call`, per description call: `space_id`, `label`, `llm_s`,
    `input_chars`, `input_tokens`, `output_tokens`, `descriptions`, `outcome`.
  - `summarize.end`, per run: `space_id`, `duration_s`, `llm_calls`,
    `indexed`, `cached`, `skipped_low_business_relevance`, `coverage`,
    `input_tokens`, `output_tokens`, `total_tokens`, and `stopped_early` when
    the run stopped early.
  - `analyze.step`, per first-indexing step (`analyze_directory`,
    `build_call_graph`, `business_context`, `business_relevance`,
    `export_knowledge_base`): `space_id`, `step`, `duration_s`, plus the
    step's counts or tokens.

  The attribute `event` names each record. Message text is unchanged.

### Changed

- On Create space, Output language now comes first in Analysis options, and
  the "Experimental" badge marks only the business relevance option instead
  of the whole box.
- Upgraded the C# grammar (`tree-sitter-c-sharp`) from 0.23.5 to 0.24.0, which
  parses C# 14 extension blocks. On code without them, components and call
  edges are unchanged.

### Fixed

- Vue (`.vue`), Svelte (`.svelte`), Razor (`.razor`, `.cshtml`) and SQL
  (`.sql`) files are now counted among a space's skipped files. They were
  dropped without a count, so a Vue or Razor app could look fully indexed
  when it was only partly indexed (#127).
- Kotlin locals declared inside a property's value, such as a lambda
  (`val onPay = { val fee = ... }`), a `by lazy { }` block or a getter, were
  indexed as members of the class. One with the same name as a real member,
  or as another local, shared its id and replaced it, so the member lost its
  source, calls and description. They are no longer indexed. Functions of an
  anonymous object assigned to a property are still indexed. V2 spaces only.
- Spaces that don't score business relevance (created without
  `omit_low_business_relevance`) reported every function and method as tier
  `low` with score 0 in the space statistics, in component details from the
  MCP tools and REST API, and in vector metadata, as if no function mattered.
  An unscored component now has no relevance tier or score, and the statistics
  report no tiers. Spaces that score relevance are unchanged. Re-index a space
  to clear tiers stored by earlier releases.
- C# calls on a parameter typed with a class name (`void Ship(Order order)`)
  or on a local declared with `var x = new Order()` had no call-graph edge,
  because the receiver's type was not recognized. Both now resolve to the
  receiver type's method, so these calls and their callers appear in the call
  graph.
- A C# call on a receiver whose type name is declared by more than one type
  in the space (for example `Billing.Order` and `Shipping.Order`) was linked
  to whichever class was indexed first. Such a receiver is now left untyped
  and its call gets no edge, because the type can't be told apart without
  namespace resolution.
- C# extension-method calls were linked by method name alone to the first
  extension method indexed with that name, so when several shared a name (one
  `ToDto()` per type, or overloads in one static class), calls went to the
  wrong one and the others showed no callers. A call is now matched to the
  extension method whose `this` parameter has the receiver's type. A call on a
  type that no extension method with that name can accept, such as
  `List<int>.Add` when the only `Add` extension is for a repository class, gets
  no edge.

  Known limit: when the receiver's type is unknown (for example an injected
  field, a method result or a chained call) and several extension methods share
  the name, the call is still linked to the first one indexed, which can be
  wrong. This is deliberate: most C# receivers are still untyped, and adding no
  edge would drop more correct edges than wrong ones. An extension method whose
  `this` type is an interface, a generic parameter or a base class still links
  when there is no exact match, because inheritance isn't tracked.

## [1.2.0] - 2026-12-01

### Added

- The C# parser indexes more of the language: enum members (as constants),
  delegates (as interfaces), and a positional record's parameters (as member
  variables), so these symbols appear in the catalog alongside the rest.
- Strict coverage gate for summarization: a run now fails with
  `incomplete_coverage` when an eligible function or method is left without a
  generated description, instead of completing with silent gaps. Coverage (N/N)
  is surfaced on the pipeline status.
- English and Japanese UI, with a language switcher in the header that is
  remembered in the browser. New spaces can set an output language for
  generated descriptions and the Space Overview (`analysis_language`,
  `overview_language`), and refresh keeps it. The overview language can also be
  chosen when generating or regenerating an overview.

### Changed

- The `list_spaces` and `list_hyperspaces` MCP tools return one page at a time
  instead of every record, so they stay usable with thousands of spaces. Items
  carry only the fields needed to pick one (full detail stays in
  `get_space_details` / `get_hyperspace_details`), sorted by id with offset
  paging and `has_more` / `next_offset`. The page size is set by the server
  (`mcp.list_page_size`, default 100). The REST API is unchanged.
- The `find_component`, `show_component`, and `search_components` MCP tools
  return the generated business description instead of the heuristic
  placeholder text, matching the REST API and semantic search.
- Removed the `overwritten_components` statistic from `status.json` and the
  `get_stats` / `get_space_details` MCP tools. It always reported 0.

- Summarization sizes its input batches by an operator-configured token budget
  (`CODEKB_SUMMARIZATION_INPUT_TOKEN_BUDGET`) instead of a character ceiling, so
  a batch fits the model's context window. Oversized groups are split and
  reconciled adaptively, down to one function per call, and stop re-sending once
  a round makes no progress. Packed call-graph context uses a compact JSON
  format. Replaces `summarization.max_input_chars`.
- Raised the Bedrock output cap (`CODEKB_BEDROCK_MAX_TOKENS`) to 128000.

### Fixed

- C# member and parameter names were taken from the type when the type was a
  simple name (`DateTime CreatedAt` indexed as `DateTime`), which collapsed
  distinct members onto one id and lost source, calls, and descriptions for the
  rest. Names are now read from the declaration's `name` field.
- C# extension-method calls (`value.Slugify()`) were missing from the call
  graph; they now resolve to the extension method's definition.
- Kotlin extension properties were indexed without their receiver type, so
  `val Order.isEligible` got the same id as `fun isEligible` in the same file
  and replaced it, losing the function's source, calls, and description. The id
  now includes the receiver (`Order.isEligible`), as it already did for
  extension functions. V2 spaces only.
- Kotlin companion object members were indexed as class members, so a companion
  member and a class member with the same name shared an id and one was lost.
  Companion members now carry the companion's name in the id
  (`Order.Companion.create`, or `Shop.Factory.open` for a named companion), and
  calls such as `Order.empty()` still resolve. V2 spaces only.
- A field or property and a method with the same name in one class shared an
  id, so one was lost along with its source, calls, and description. The
  field now gets its kind as a suffix (`Foo.bar#variable`, `Foo.BAR#constant`)
  while the method keeps its id, and a bare call `bar()` resolves to the
  method. V2 spaces only.
- Summarization retry and batch-packing edge cases, including identical
  oversized prompts being re-sent.
- Git URL validation rejects URLs whose allowlisted host could differ from the
  host git connects to: a percent-encoded user name or host, or an authority
  that `urlparse` and git split differently (such as
  `ssh://git@github.com?@evil.example.net/...`). A malformed bracketed host now
  returns a validation error.
- OAuth `code` and `state` values no longer appear in traces or the DEBUG
  request log. FastAPI's built-in telemetry, which recorded the raw query
  string, is turned off.
- A space that failed during upload or deletion lost its owner and provenance
  in `status.json`. The failed status now keeps them, so the owner can still
  see the space and retry.

## [1.1.0] - 2026-11-27

### Added

- Human-friendly `display_name` labels for components in the UI and REST API,
  derived from the component id (parent-qualified, with file-hash and overload
  suffixes stripped). Not persisted and not exposed to the service, MCP tools, or
  the agent, so it stays a presentation-only concern.

### Changed

- Newly minted component ids use an angle-bracket path-hash prefix
  (`stem<digest>`). Existing ids keep their legacy form across a refresh, and V1
  spaces and full-index creation are unaffected.
- Component names are now derived from the id; the separately persisted `_name`
  field was removed. Overload discriminators use a `#` separator.
- `search_components` in the MCP layer strips the `space_id::` prefix before
  matching, so patterns match ids the same way the UI does.
- Third-party log level can be set independently of `CODEKB_LOG_LEVEL`.
- Authorization allow decisions log at DEBUG; denies stay at INFO.
- Upgraded `aws-opentelemetry-distro` to 0.24.0.
- Bumped frontend dependencies (vite, react-router, katex, mermaid).

### Fixed

- `display_name` now shows in Semantic Search and Global Search results.
- Stale component details are cleared when a new search starts.
- CDK deployment validation findings.
- `setup_aws.sh` IAM policy grants `GetIndex` on the index ARN and
  `kms:DescribeKey`.
- Local setup docs and the SPA route used by the e2e test.

## [1.0.0] - Initial baseline

First tracked release. Established the baseline feature set:

- Space Overviews: generated Markdown covering a codebase's business overview,
  application architecture, technology stack, and deployment architecture.
- Semantic code search over components by intent.
- Agent Hopper chat agent grounded in analyzed code, with an Impact Analysis mode.

[Unreleased]: https://github.com/awslabs/codekb/compare/v1.2.1...HEAD
[1.2.1]: https://github.com/awslabs/codekb/compare/v1.2.0...v1.2.1
[1.2.0]: https://github.com/awslabs/codekb/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/awslabs/codekb/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/awslabs/codekb/releases/tag/v1.0.0
