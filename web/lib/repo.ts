/** The public repo. Set REPO_PUBLIC to false if it ever goes private: "Run a miner" then points at /judge. */
export const REPO_URL = "https://github.com/1fakhri/quantsnare";
export const REPO_LABEL = "github.com/1fakhri/quantsnare";
export const REPO_PUBLIC = true;

/** "Run a miner": the README quickstart once public, else /judge's step 5 that explains it. */
export const RUN_A_MINER_URL = REPO_PUBLIC ? `${REPO_URL}#run-a-miner` : "/judge#run-a-miner";
