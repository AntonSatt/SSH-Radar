-- SSH Radar: precomputed statistics
--
-- Counts all of failed_logins once per ingestion, so that the panels and the
-- frontend read small views instead of aggregating millions of rows per visitor.
--
-- A new installation runs this file after 001 and 002. An existing database is
-- migrated with the same file, and running it again changes nothing. Run it as
-- the owner of failed_logins. It only reads failed_logins and ip_geolocations.
--
-- attempts is INT so that SUM(attempts) is a BIGINT, just like COUNT(*).

BEGIN;

-- ============================================================
-- Materialized View: ip_daily_stats
-- Attempts per day and source IP. Join ip_geolocations for the country.
-- source_ip is NULL for attempts without an IP. A day follows the time zone of
-- the database, as it does in the panels.
-- ============================================================
CREATE MATERIALIZED VIEW IF NOT EXISTS ip_daily_stats AS
SELECT
    date_trunc('day', timestamp)          AS day,
    source_ip,
    COUNT(*)::INT                         AS attempts
FROM failed_logins
GROUP BY 1, 2;

CREATE UNIQUE INDEX IF NOT EXISTS idx_ip_daily_stats
    ON ip_daily_stats (day, source_ip);


-- ============================================================
-- Materialized View: username_country_stats
-- Attempts per username and country.
-- country is NULL for attempts without an IP or a known country.
-- ============================================================
CREATE MATERIALIZED VIEW IF NOT EXISTS username_country_stats AS
SELECT
    fl.username,
    geo.country,
    COUNT(*)::INT                         AS attempts
FROM failed_logins fl
LEFT JOIN ip_geolocations geo ON fl.source_ip = geo.ip
GROUP BY 1, 2;

CREATE UNIQUE INDEX IF NOT EXISTS idx_username_country_stats
    ON username_country_stats (username, country);


-- ============================================================
-- Function: refresh_materialized_views()
-- Call after each ingestion run to recount everything. Readers are not
-- blocked: CONCURRENTLY needs the unique indexes above.
-- ============================================================
CREATE OR REPLACE FUNCTION refresh_materialized_views()
RETURNS void AS $$
BEGIN
    REFRESH MATERIALIZED VIEW CONCURRENTLY ip_daily_stats;
    REFRESH MATERIALIZED VIEW CONCURRENTLY username_country_stats;
END;
$$ LANGUAGE plpgsql;


-- The read-only role of Grafana, where there is one. Default privileges for
-- tables also cover materialized views, but not every database has them.
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'grafana_reader') THEN
        GRANT SELECT ON ip_daily_stats, username_country_stats TO grafana_reader;
    END IF;
END;
$$;


-- Replaced by the views above. Neither the dashboard nor the frontend read them.
DROP MATERIALIZED VIEW IF EXISTS daily_stats, monthly_stats, country_stats;

ANALYZE ip_daily_stats, username_country_stats;

COMMIT;
