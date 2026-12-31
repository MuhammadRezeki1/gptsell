BEGIN;
ALTER TABLE purchase_requests ADD COLUMN IF NOT EXISTS product_description text;
ALTER TABLE purchase_requests ADD COLUMN IF NOT EXISTS proof_media_type text;
ALTER TABLE purchase_requests ADD COLUMN IF NOT EXISTS proof_data bytea;
ALTER TABLE purchase_requests DROP CONSTRAINT IF EXISTS purchase_requests_proof_media_check;
ALTER TABLE purchase_requests ADD CONSTRAINT purchase_requests_proof_media_check
 CHECK (proof_media_type IS NULL OR proof_media_type IN ('image/png','image/jpeg','application/pdf'));
ALTER TABLE purchase_requests DROP CONSTRAINT IF EXISTS purchase_requests_proof_data_pair_check;
ALTER TABLE purchase_requests ADD CONSTRAINT purchase_requests_proof_data_pair_check
 CHECK ((proof_media_type IS NULL) = (proof_data IS NULL));
COMMIT;
