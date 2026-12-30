-- Existing Docker volumes need this once; DATABASE.sql only runs on first init.
BEGIN;
ALTER TABLE source_products ADD COLUMN IF NOT EXISTS description text;
ALTER TABLE source_products ADD COLUMN IF NOT EXISTS description_verified_at timestamptz;
ALTER TABLE source_products DROP CONSTRAINT IF EXISTS source_products_description_check;
ALTER TABLE source_products ADD CONSTRAINT source_products_description_check
  CHECK (description IS NULL OR length(description) <= 2500);

UPDATE catalog_products cp SET display_price_idr = sp.last_cost_idr + 10000
FROM source_products sp WHERE cp.source_product_id = sp.id
  AND cp.display_price_idr IS DISTINCT FROM (sp.last_cost_idr + 10000);
UPDATE catalog_products SET enabled = false WHERE enabled AND display_price_idr IS NULL;
ALTER TABLE catalog_products DROP CONSTRAINT IF EXISTS catalog_products_check1;
ALTER TABLE catalog_products DROP CONSTRAINT IF EXISTS catalog_enabled_requires_idr;
ALTER TABLE catalog_products ADD CONSTRAINT catalog_enabled_requires_idr
  CHECK (NOT enabled OR (approval_status = 'APPROVED' AND display_price_idr IS NOT NULL));
COMMIT;
