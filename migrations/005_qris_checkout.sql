-- Add QRIS image storage and verified payment states to an existing volume.
BEGIN;
ALTER TABLE purchase_requests ADD COLUMN IF NOT EXISTS paid_at timestamptz;
ALTER TABLE purchase_requests ADD COLUMN IF NOT EXISTS payment_reference text;
ALTER TABLE purchase_requests DROP CONSTRAINT IF EXISTS purchase_requests_status_check;
ALTER TABLE purchase_requests ADD CONSTRAINT purchase_requests_status_check
 CHECK(status IN ('QUOTED','WAITING_PAYMENT','PAYMENT_REVIEW','PAID','CANCELLED'));
ALTER TABLE purchase_requests DROP CONSTRAINT IF EXISTS purchase_requests_paid_check;
ALTER TABLE purchase_requests ADD CONSTRAINT purchase_requests_paid_check
 CHECK (status <> 'PAID' OR (paid_at IS NOT NULL AND NULLIF(btrim(payment_reference),'') IS NOT NULL));
CREATE UNIQUE INDEX IF NOT EXISTS purchase_requests_payment_reference
 ON purchase_requests(payment_reference) WHERE payment_reference IS NOT NULL;
CREATE TABLE IF NOT EXISTS qris_asset (
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
 media_type text NOT NULL CHECK(media_type IN ('image/png','image/jpeg')),
 image_data bytea NOT NULL,
 uploaded_at timestamptz NOT NULL DEFAULT now()
);
COMMIT;
