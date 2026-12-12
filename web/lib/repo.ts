/**
 * The public repo (UI gate 1 minor: no dead link before go-public). While the repo is private a
 * link to it 404s for every judge, so the footer shows it as STAGED text and in-app actions point
 * at /judge's step 5 instead. Flip REPO_PUBLIC to true the moment the repo is public.
 */
export const REPO_URL = "https://github.com/1fakhri/quantsnare";
export const REPO_LABEL = "github.com/1fakhri/quantsnare";
export const REPO_PUBLIC = false;

/** "Run a miner": the README quickstart once public, else /judge's staged step 5 that explains it. */
export const RUN_A_MINER_URL = REPO_PUBLIC ? `${REPO_URL}#run-a-miner` : "/judge#run-a-miner";
