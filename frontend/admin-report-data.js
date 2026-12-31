// Pure calculations for provider reports. No browser storage, credentials or DOM.
const adminReportData = (() => {
  function numeric(value) {
    return (typeof value === "number" || typeof value === "string" && value.trim() !== "") && Number.isFinite(Number(value));
  }

  function engagementEstimate(activity, traffic, selectedRange) {
    const total = activity.engagement?.value;
    const sessions = traffic?.metrics?.find(metric => metric.label === "Distinct visitors / sessions")?.value;
    const matchingDates = [activity, traffic].every(report => report?.range?.timezone === "UTC" &&
      report.range.start === selectedRange.get("start") && report.range.end === selectedRange.get("end"));
    const available = activity.status === "ok" && traffic?.status === "ok" && !traffic.partialRange && !traffic.stale && !activity.stale && matchingDates &&
      Number.isFinite(total) && total >= 0 && Number.isSafeInteger(sessions) && sessions > 0;
    return { label: "Estimated active engagement time per session", value: available ? total / sessions : null, format: "seconds",
      note: "Estimate: total active time ÷ GoatCounter distinct sessions for the same dates. Page coverage, delivery and freshness differ; individual sessions are not matched." +
        (available ? "" : " Requires measured active time and a positive distinct-session count for this range.") };
  }

  function trendSeries(rows, columns) {
    return columns.map((column, index) => {
      const values = rows.map(row => numeric(row[column.key]) ? Number(row[column.key]) : 0);
      return { ...column, maximum: Math.max(0, ...values) || 1, side: index ? "right" : "left" };
    });
  }

  function pageCounts(report) {
    const label = report.columns.find(column => column.format === "text");
    const count = report.columns.find(column => column.format === "number");
    if (!label || !count || report.title === "Brackets by day and type") return null;
    const rows = report.rows.filter(row => numeric(row[count.key]) && Number(row[count.key]) >= 0)
      .sort((a, b) => Number(b[count.key]) - Number(a[count.key]));
    const total = rows.reduce((sum, row) => sum + Number(row[count.key]), 0);
    return { label, count, rows, total };
  }

  function refreshPlan(providers, loaded) {
    const available = [...loaded.values()].filter(({ data }) => data.status === "ok" && !data.exportPending && !data.stale).length;
    const retryAt = Date.parse(loaded.get("goatcounter")?.data.exportRetryAt);
    const delayed = providers.filter(provider => {
      const data = loaded.get(provider)?.data;
      return data?.retryAfter || data?.status === "unavailable";
    });
    const shortRetry = delayed.every(provider => loaded.get(provider).data.retryAfter === 30);
    return { available, retryAt, delayed, shortRetry };
  }

  return { numeric, engagementEstimate, trendSeries, pageCounts, refreshPlan };
})();
