"""n8n connector: n8n workflow executions -> a fingerprinted snapshot -> `evalcore` input
(docs/EVAL_CORE.md).

    python -m data.n8n pull    --mapping M.json --snapshot S.json
    python -m data.n8n analyse --mapping M.json --snapshot S.json --out DIR

`pull` reads executions through n8n's public REST API (key in the N8N_API_KEY environment
variable, never in a file) and keeps only the fields the mapping names: node outputs are dropped
as soon as the mapped fields are taken, and the workflow definition is kept only as a hash.
n8n prunes finished executions after its retention period, so `pull` merges into the existing
snapshot and has to run more often than that.

Modules (each imports only from modules above it, and from `evalcore`):

    mapping   the per-workflow mapping (which node and fields are the case, outcome, run,
              version and slice attributes)
    fetch     the REST client, extraction and the snapshot file
    build     snapshot + mapping -> evalcore.types.EvalData
    export    evalcore.types.EvalReport -> tables, report.json and summary.md
    __main__  the command line
"""
