-- Store only Telegram message IDs and timestamps, never payment images or credentials.
BEGIN;
ALTER TABLE purchase_requests ADD COLUMN IF NOT EXISTS proof_message_id bigint;
ALTER TABLE purchase_requests ADD COLUMN IF NOT EXISTS proof_received_at timestamptz;
ALTER TABLE purchase_requests ADD COLUMN IF NOT EXISTS approved_by_admin_id bigint;
ALTER TABLE purchase_requests ADD COLUMN IF NOT EXISTS fulfillment_message_id bigint;
ALTER TABLE purchase_requests ADD COLUMN IF NOT EXISTS fulfilled_at timestamptz;
ALTER TABLE purchase_requests DROP CONSTRAINT IF EXISTS purchase_requests_proof_pair_check;
ALTER TABLE purchase_requests ADD CONSTRAINT purchase_requests_proof_pair_check
 CHECK ((proof_message_id IS NULL) = (proof_received_at IS NULL));
ALTER TABLE purchase_requests DROP CONSTRAINT IF EXISTS purchase_requests_fulfillment_pair_check;
ALTER TABLE purchase_requests ADD CONSTRAINT purchase_requests_fulfillment_pair_check
 CHECK ((fulfillment_message_id IS NULL) = (fulfilled_at IS NULL));
COMMIT;
