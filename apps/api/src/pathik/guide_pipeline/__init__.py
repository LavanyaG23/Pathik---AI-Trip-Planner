"""Build, check, review and publish city guides.

The pipeline runs offline, on a person's machine or in a job, never inside a request:

    ingest  ->  draft  ->  check  ->  review  ->  publish

Each step leaves a file in the workspace, so every guide can be audited: the source passages it
was built from, the draft, the reviewer's decisions, and the published result.
"""
