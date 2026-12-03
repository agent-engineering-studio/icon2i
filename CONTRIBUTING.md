# Contributing

Issues and pull requests are welcome.

- Run `make check` before pushing: ruff, `mypy --strict` and pytest must be
  clean, the same gate CI runs.
- `None` means "the run does not say", never zero; nothing reads the clock.
- No import of the project's other libraries, nor of Limen: a test checks it.
  `limen-common` is the shared base every library may use.
- Commits follow [Conventional Commits](https://www.conventionalcommits.org/).
- Contributions are accepted under the project's license, Apache-2.0
  (section 5 of the license: inbound = outbound). No separate CLA.
