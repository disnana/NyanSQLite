---
layout: home

hero:
  name: "NyanSQLite"
  text: "Pydantic-native SQLite Wrapper"
  tagline: "Register Pydantic models and read the rows and fields you need from SQLite."
  image:
    src: /logo.svg
    alt: NyanSQLite Logo
  actions:
    - theme: brand
      text: Get Started
      link: /en/guide
    - theme: alt
      text: Changelog
      link: /en/changelog
    - theme: alt
      text: GitHub
      link: https://github.com/disnana/NyanSQLite

features:
  - title: "Model registration"
    details: "Create tables from type hints and check existing schemas at registration."
    link: /en/guide
  - title: "Lists, aggregates and paging"
    details: "Validate a summary, compute totals in SQL and page through records with tied timestamps."
    link: /en/read_options
  - title: "Streaming reads"
    details: "Iterate over validated models or selected fields in integer primary key order."
    link: /en/streaming
  - title: "Ordered key reads, admission and storage"
    details: "Read IDs in request order, tune admission and lock waits, and check free space before migration."
    link: /en/scale_options
  - title: "Filters and full-text search"
    details: "Use field filters or FTS5 to find records. Select individual fields to retrieve dictionaries."
    link: /en/tutorial
  - title: "Async operations"
    details: "Use NyanSQLiteAIO for asynchronous reads, writes and streaming."
    link: /en/async
  - title: "Transactions"
    details: "Commit related operations together or roll them back on failure."
    link: /en/transactions
  - title: "Schema changes"
    details: "Diagnose missing or renamed columns and plan a migration."
    link: /en/error_handling
---
