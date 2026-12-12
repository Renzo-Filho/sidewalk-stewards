# Changelog

All notable changes to this fork are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- Continuous integration: the front end is linted and built, and the API tests run, on every push and pull request.

### Changed
- The model scripts moved from `backend/stewards_files/boston/stewards_scripts/` to `backend/stewards_scripts/`. The README's data step (`rm -rf backend/stewards_files`) deleted them.
- The Dorchester sample (`network.geojson`, `polygons.geojson`, `meta/`) moved from `public/` to `samples/dorchester/`, so production builds no longer ship it.

### Removed
- Compiled Python files (`__pycache__`) and a generated output folder that were committed by mistake.
