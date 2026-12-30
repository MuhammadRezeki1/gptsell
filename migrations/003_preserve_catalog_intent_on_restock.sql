-- Keep the reviewed publication intent when supplier stock or IDR price is absent.
-- Buyer queries still require a fresh AVAILABLE snapshot and current IDR price.
BEGIN;
ALTER TABLE catalog_products DROP CONSTRAINT IF EXISTS catalog_enabled_requires_idr;
ALTER TABLE catalog_products DROP CONSTRAINT IF EXISTS catalog_enabled_requires_approval;
ALTER TABLE catalog_products ADD CONSTRAINT catalog_enabled_requires_approval
  CHECK (NOT enabled OR approval_status = 'APPROVED');
COMMIT;
