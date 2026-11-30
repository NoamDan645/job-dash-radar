using System.Net;
using System.Text.RegularExpressions;
using Dapper;
using Npgsql;

// The site: reads jobs from PostgreSQL and saves what I did with each one.
// It never writes jobs; only the pipeline does that.

var builder = WebApplication.CreateBuilder(args);

var connectionString = new NpgsqlConnectionStringBuilder
{
    Host = Environment.GetEnvironmentVariable("POSTGRES_HOST") ?? "localhost",
    Port = 5432,
    Username = "noam",
    Password = Environment.GetEnvironmentVariable("POSTGRES_PASSWORD"),
    Database = "jobradar",
}.ConnectionString;
builder.Services.AddSingleton(NpgsqlDataSource.Create(connectionString));

var app = builder.Build();
app.UseDefaultFiles();
app.UseStaticFiles();

const int UserId = 1;
const string TodayStart = "(date_trunc('day', now() AT TIME ZONE 'Asia/Jerusalem') AT TIME ZONE 'Asia/Jerusalem')";
const string SourcePriority =
    "CASE j.ats_type WHEN 'comeet' THEN 1 WHEN 'greenhouse' THEN 1 WHEN 'sheet' THEN 2 " +
    "WHEN 'excel' THEN 2 WHEN 'techmap' THEN 3 WHEN 'eyeing' THEN 3 ELSE 4 END";
const string NoActionOnAnyCopy = """
    NOT EXISTS (SELECT 1 FROM applications a2 JOIN job_postings j2 ON j2.job_id = a2.job_id
                WHERE a2.user_id = @user AND j2.dedupe_key = j.dedupe_key)
    """;
// When the job first reached our site: the first time any source showed it
// (a job seen in Techmap last week and in Telegram today is not new today)
const string SeenAt = "(SELECT min(p.first_seen_at) FROM job_postings p WHERE p.dedupe_key = j.dedupe_key)";
// ...and how many days ago that was, in Israel time (0 = today, 1 = yesterday)
const string SeenDaysAgo =
    "((now() AT TIME ZONE 'Asia/Jerusalem')::date - (" + SeenAt + " AT TIME ZONE 'Asia/Jerusalem')::date)";
string[] statuses = ["saved", "applied", "interview", "offer", "rejected", "not_relevant"];
string[] appliedStatuses = ["applied", "interview", "offer", "rejected"];

app.MapGet("/health", async (NpgsqlDataSource db) =>
{
    await using var conn = await db.OpenConnectionAsync();
    await conn.ExecuteScalarAsync<int>("SELECT 1");
    return Results.Ok(new { status = "ok" });
});

// The job's text for the details panel, as plain text (the page shows it as text, never as HTML)
app.MapGet("/api/job", async (NpgsqlDataSource db, string id) =>
{
    await using var conn = await db.OpenConnectionAsync();
    var job = await conn.QuerySingleOrDefaultAsync(
        "SELECT description, level, work_mode, min_years_experience, seniority FROM job_postings WHERE job_id = @id",
        new { id });
    if (job is null)
    {
        return Results.NotFound();
    }
    // every source this job was found in (same company + title), with its own link
    var copies = await conn.QueryAsync(
        """
        SELECT ats_type AS source, source_key, url, first_seen_at, posted_at, status
        FROM job_postings
        WHERE dedupe_key = (SELECT dedupe_key FROM job_postings WHERE job_id = @id)
        ORDER BY first_seen_at
        """,
        new { id });
    return Results.Ok(new
    {
        description = ToPlainText((string?)job.description),
        level = (string?)job.level,
        work_mode = (string?)job.work_mode,
        min_years_experience = (short?)job.min_years_experience,
        seniority = (string?)job.seniority,
        copies = copies.Select(c => (IDictionary<string, object>)c),
    });
});

app.MapGet("/api/jobs", async (NpgsqlDataSource db, string? view, string? role, string? q, bool? junior) =>
{
    var where = new List<string>();
    var args = new DynamicParameters(new { user = UserId });

    where.Add((view ?? "todo") switch
    {
        "todo" => "m.job_id IS NOT NULL AND j.status = 'open' AND a.status IS NULL",
        "saved" => "a.status = 'saved'",
        "applied" => "a.status = 'applied'",
        "interview" => "a.status IN ('interview', 'offer')",
        "done" => "a.status IN ('rejected', 'not_relevant')",
        _ => "(m.job_id IS NOT NULL OR a.status IS NOT NULL)",
    });
    if (!string.IsNullOrWhiteSpace(role))
    {
        where.Add("j.role_family = @role");
        args.Add("role", role);
    }
    if (!string.IsNullOrWhiteSpace(q))
    {
        where.Add("(j.title ILIKE @q OR COALESCE(j.company_name, c.name) ILIKE @q OR j.city ILIKE @q)");
        args.Add("q", $"%{q.Trim()}%");
    }
    if (junior == true)
    {
        where.Add("j.seniority = 'junior'");
    }

    // In the to-do list, the same job from several sources shows once (from the source
    // with the most details), and disappears once I acted on any copy of it.
    var isTodo = (view ?? "todo") == "todo";
    if (isTodo)
    {
        where.Add(NoActionOnAnyCopy);
    }

    var select = $"""
        SELECT {(isTodo ? "DISTINCT ON (j.dedupe_key)" : "")}
               j.job_id, j.title, COALESCE(j.company_name, c.name) AS company, j.city,
               j.role_family, j.level, j.work_mode, j.min_years_experience, j.seniority, j.url,
               length(coalesce(j.description, '')) > 50 AS has_description,
               (SELECT array_agg(DISTINCT j2.ats_type || coalesce(':' || j2.source_key, ''))
                FROM job_postings j2
                WHERE j2.dedupe_key = j.dedupe_key AND j2.status = 'open' AND j2.job_id <> j.job_id
                  AND (j2.ats_type, coalesce(j2.source_key, '')) <> (j.ats_type, coalesce(j.source_key, ''))
               ) AS also_in,
               j.ats_type AS source, j.source_key, j.status AS job_status, j.first_seen_at, j.posted_at,
               {SeenAt} AS seen_at, {SeenDaysAgo} AS seen_days_ago,
               m.score, m.reason, m.matched_at,
               a.status AS app_status, a.notes, a.applied_at, a.updated_at
        FROM job_postings j
        LEFT JOIN companies c ON c.company_id = j.company_id
        LEFT JOIN job_matches m ON m.job_id = j.job_id AND m.user_id = @user
        LEFT JOIN applications a ON a.job_id = j.job_id AND a.user_id = @user
        WHERE {string.Join(" AND ", where)}
        {(isTodo ? $"ORDER BY j.dedupe_key, {SourcePriority}, m.score DESC" : "")}
        """;
    // the to-do list goes by the day the job reached the site, newest first, best match first
    var order = isTodo
        ? "seen_days_ago, score DESC, matched_at DESC"
        : "updated_at DESC NULLS LAST, matched_at DESC";
    var sql = $"SELECT * FROM ({select}) jobs ORDER BY {order} LIMIT 2000";

    await using var conn = await db.OpenConnectionAsync();
    var rows = await conn.QueryAsync(sql, args);
    return Results.Ok(rows.Select(r => (IDictionary<string, object>)r));
});

app.MapGet("/api/stats", async (NpgsqlDataSource db) =>
{
    var sql = $"""
        SELECT
          (SELECT count(DISTINCT j.dedupe_key) FROM job_matches m JOIN job_postings j ON j.job_id = m.job_id
             WHERE m.user_id = @user AND j.status = 'open' AND {NoActionOnAnyCopy}) AS todo,
          (SELECT count(DISTINCT j.dedupe_key) FROM job_matches m JOIN job_postings j ON j.job_id = m.job_id
             WHERE m.user_id = @user AND j.status = 'open' AND {SeenDaysAgo} = 0
               AND {NoActionOnAnyCopy}) AS new_today,
          (SELECT count(*) FROM applications WHERE user_id = @user AND applied_at IS NOT NULL) AS applied,
          (SELECT count(*) FROM applications WHERE user_id = @user AND applied_at >= {TodayStart}) AS applied_today,
          (SELECT count(*) FROM applications WHERE user_id = @user AND status IN ('interview', 'offer')) AS interviews,
          (SELECT count(*) FROM applications WHERE user_id = @user AND status = 'saved') AS saved,
          (SELECT count(*) FROM applications WHERE user_id = @user AND status = 'applied') AS waiting,
          (SELECT count(*) FROM applications WHERE user_id = @user AND status IN ('rejected', 'not_relevant')) AS done,
          (SELECT count(*) FROM job_postings WHERE status = 'open') AS open_jobs,
          (SELECT max(finished_at) FROM scan_runs WHERE error IS NULL) AS last_scan,
          (SELECT count(*) FROM (
             SELECT DISTINCT ON (ats_type, company_id, source_key) error FROM scan_runs
             WHERE finished_at > now() - interval '1 day'
             ORDER BY ats_type, company_id, source_key, scan_id DESC) latest
           WHERE error IS NOT NULL) AS failed_scans
        """;
    await using var conn = await db.OpenConnectionAsync();
    var row = await conn.QuerySingleAsync(sql, new { user = UserId });
    return Results.Ok((IDictionary<string, object>)row);
});

app.MapPost("/api/applications", async (NpgsqlDataSource db, ApplicationUpdate update) =>
{
    await using var conn = await db.OpenConnectionAsync();

    // "new" means: forget what I did, put the job back in the to-do list
    if (update.Status == "new")
    {
        await conn.ExecuteAsync(
            "DELETE FROM applications WHERE user_id = @user AND job_id = @JobId",
            new { user = UserId, update.JobId });
        return Results.Ok();
    }
    if (!statuses.Contains(update.Status))
    {
        return Results.BadRequest(new { error = $"unknown status: {update.Status}" });
    }

    await conn.ExecuteAsync(
        """
        INSERT INTO applications (user_id, job_id, status, notes, applied_at, updated_at)
        VALUES (@user, @JobId, @Status, @Notes, CASE WHEN @Applied THEN now() END, now())
        ON CONFLICT (user_id, job_id) DO UPDATE SET
            status = EXCLUDED.status,
            notes = COALESCE(EXCLUDED.notes, applications.notes),
            applied_at = COALESCE(applications.applied_at, EXCLUDED.applied_at),
            updated_at = now()
        """,
        new { user = UserId, update.JobId, update.Status, update.Notes, Applied = appliedStatuses.Contains(update.Status) });
    return Results.Ok();
});

app.Run();

// Comeet and Greenhouse send HTML: keep its line breaks and list items, drop the tags
static string ToPlainText(string? html)
{
    if (string.IsNullOrWhiteSpace(html))
    {
        return "";
    }
    var text = Regex.Replace(html, @"<\s*(br|/p|/div|/li|/h\d|/tr)[^>]*>", "\n", RegexOptions.IgnoreCase);
    text = Regex.Replace(text, @"<\s*li[^>]*>", "• ", RegexOptions.IgnoreCase);
    text = Regex.Replace(text, @"<[^>]+>", "");
    text = WebUtility.HtmlDecode(text);
    text = Regex.Replace(text, @"[ \t ]+", " ");
    text = Regex.Replace(text, @" ?\n ?", "\n");
    text = Regex.Replace(text, @"\n{3,}", "\n\n");
    return text.Trim();
}

record ApplicationUpdate(string JobId, string Status, string? Notes);
