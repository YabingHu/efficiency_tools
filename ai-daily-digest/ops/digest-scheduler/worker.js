const workflowUrl =
  "https://api.github.com/repos/YabingHu/efficiency_tools/actions/workflows/ai-daily-digest.yml/dispatches";

export default {
  async scheduled(_controller, env) {
    if (!env.GH_DIGEST_DISPATCH_TOKEN) {
      throw new Error("Missing GH_DIGEST_DISPATCH_TOKEN");
    }

    const response = await fetch(workflowUrl, {
      method: "POST",
      headers: {
        Accept: "application/vnd.github+json",
        Authorization: `Bearer ${env.GH_DIGEST_DISPATCH_TOKEN}`,
        "Content-Type": "application/json",
        "User-Agent": "ai-daily-digest-scheduler",
        "X-GitHub-Api-Version": "2026-03-10",
      },
      body: JSON.stringify({
        ref: "main",
        inputs: { scheduled_run: true },
        return_run_details: true,
      }),
    });

    if (!response.ok) {
      throw new Error(`GitHub workflow dispatch failed with HTTP ${response.status}`);
    }

    if (response.status === 200) {
      const run = await response.json();
      console.log(`Dispatched AI Daily Digest run ${run.workflow_run_id}`);
    } else {
      console.log("GitHub accepted the AI Daily Digest dispatch");
    }
  },
};
