BEGIN;
ALTER TABLE purchase_requests ADD COLUMN IF NOT EXISTS rejected_at timestamptz;
ALTER TABLE purchase_requests ADD COLUMN IF NOT EXISTS rejection_reason text;
ALTER TABLE purchase_requests DROP CONSTRAINT IF EXISTS purchase_requests_status_check;
ALTER TABLE purchase_requests ADD CONSTRAINT purchase_requests_status_check
 CHECK(status IN ('QUOTED','WAITING_PAYMENT','PAYMENT_REVIEW','REJECTED','PAID','CANCELLED'));
ALTER TABLE purchase_requests DROP CONSTRAINT IF EXISTS purchase_requests_rejection_reason_length_check;
ALTER TABLE purchase_requests ADD CONSTRAINT purchase_requests_rejection_reason_length_check
 CHECK (rejection_reason IS NULL OR length(rejection_reason) <= 500);
COMMIT;
