// frontend/src/components/useScan.js - start a fresh check and follow its progress
import { useEffect, useState } from "react";
import { getScanStatus, getScans, startScan, startScans } from "../apiExtra";

// One account
export function useScan(accountId, onDone) {
  const [run, setRun] = useState(null); // latest scan run: {status: none|running|done|failed, error, ...}
  const [error, setError] = useState("");
  const running = run?.status === "running";

  useEffect(() => {
    setRun(null); setError("");
    if (accountId) getScanStatus(accountId).then(setRun).catch(() => {});
  }, [accountId]);

  useEffect(() => {
    if (!running) return;
    const timer = setInterval(async () => {
      try {
        const r = await getScanStatus(accountId);
        setRun(r);
        if (r.status !== "running") { clearInterval(timer); onDone?.(r); }
      } catch (e) {
        setError(e.message);
      }
    }, 3000);
    return () => clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [running, accountId]);

  const start = async () => {
    setError("");
    try { setRun(await startScan(accountId)); } catch (e) { setError(e.message); }
  };
  return { run, running, error, start };
}

// Several accounts at once (only pass accounts that have a role; demo accounts are skipped by the API anyway)
export function useScans(accountIds, onDone) {
  const key = accountIds.join(",");
  const [runs, setRuns] = useState({}); // account id -> latest run
  const [error, setError] = useState("");
  const list = Object.values(runs);
  const running = list.some((r) => r.status === "running");
  const asMap = (r) => Object.fromEntries(r.runs.map((x) => [x.account_id, x]));

  useEffect(() => {
    setRuns({}); setError("");
    if (accountIds.length) getScans(accountIds).then((r) => setRuns(asMap(r))).catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  useEffect(() => {
    if (!running) return;
    const timer = setInterval(async () => {
      try {
        const r = await getScans(accountIds);
        setRuns(asMap(r));
        if (!r.runs.some((x) => x.status === "running")) { clearInterval(timer); onDone?.(asMap(r)); }
      } catch (e) {
        setError(e.message);
      }
    }, 3000);
    return () => clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [running, key]);

  const start = async () => {
    setError("");
    try { setRuns(asMap(await startScans(accountIds))); } catch (e) { setError(e.message); }
  };
  return {
    runs, running, error, start,
    total: list.length,
    finished: list.filter((r) => r.status !== "running").length,
    failed: list.filter((r) => r.status === "failed"),
  };
}