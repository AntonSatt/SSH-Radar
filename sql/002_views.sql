-- SSH Radar: Views
-- Provides a convenient query interface. The statistics are in 003_precomputed_stats.sql.

BEGIN;

-- ============================================================
-- View: login_attempts_geo
-- Joins failed logins with geolocation data for easy querying
-- ============================================================
CREATE OR REPLACE VIEW login_attempts_geo AS
SELECT
    fl.id,
    fl.username,
    fl.source_ip,
    fl.timestamp,
    fl.terminal,
    fl.protocol,
    geo.country_code,
    geo.country,
    geo.city,
    geo.latitude,
    geo.longitude,
    geo.asn
FROM failed_logins fl
LEFT JOIN ip_geolocations geo ON fl.source_ip = geo.ip;


COMMIT;
