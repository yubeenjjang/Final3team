-- Operator-only metadata check for the three synthetic jobs already submitted.
-- No messages, answers, tokens, user identities or destination data are read.
-- attempt is a worker claim count, NOT an OpenAI request count.
BEGIN READ ONLY;

SELECT run_id, run_status, attempt, queued_at, started_at, ended_at
FROM public.assistant_runs
WHERE run_id IN (
    'run_01MAJT25MJACNV7GE67GG3G8AN',
    'run_01MAJT35A7RSDPMCE0HASM8NK4',
    'run_01MAJT3PWX5Q7HPAN1JH6FJ4PE'
)
ORDER BY queued_at;

COMMIT;
