-- PostgreSQL 15+ MVP schema. Apply through migration tooling; no secrets here.
BEGIN;
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE TABLE suppliers (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 telegram_peer_id bigint NOT NULL UNIQUE,
 display_name text NOT NULL,
 permission_confirmed boolean NOT NULL DEFAULT false,
 enabled boolean NOT NULL DEFAULT false,
 menu_config jsonb NOT NULL DEFAULT '{}',
 created_at timestamptz NOT NULL DEFAULT now(),
 CHECK (NOT enabled OR permission_confirmed)
);
CREATE TABLE source_products (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 supplier_id uuid NOT NULL REFERENCES suppliers(id),
 source_key text NOT NULL,
 source_name text NOT NULL,
 description text CHECK (description IS NULL OR length(description) <= 2500),
 description_verified_at timestamptz,
 category text NOT NULL DEFAULT 'GPT',
 last_stock integer CHECK(last_stock >= 0),
 supplier_stock integer CHECK(supplier_stock >= 0),
 last_cost_idr bigint CHECK(last_cost_idr >= 0),
 last_cost_usd numeric(12,2) CHECK(last_cost_usd >= 0),
 availability text NOT NULL DEFAULT 'UNKNOWN' CHECK(availability IN ('AVAILABLE','SOLD_OUT','UNKNOWN')),
 last_verified_at timestamptz,
 last_seen_at timestamptz,
 UNIQUE(supplier_id,source_key),
 CHECK ((availability='AVAILABLE' AND last_stock IS NOT NULL AND last_stock>0) OR
        (availability='SOLD_OUT' AND last_stock IS NOT NULL AND last_stock=0) OR availability='UNKNOWN')
);
CREATE TABLE sync_runs (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 supplier_id uuid NOT NULL REFERENCES suppliers(id),
 status text NOT NULL CHECK(status IN ('STARTED','SUCCESS','PARTIAL','FAILED','SKIPPED')),
 started_at timestamptz NOT NULL DEFAULT now(),
 ended_at timestamptz,
 parsed_count integer NOT NULL DEFAULT 0 CHECK(parsed_count >= 0),
 error_code text,
 CHECK(ended_at IS NULL OR ended_at >= started_at)
);
CREATE UNIQUE INDEX only_one_active_run_per_supplier ON sync_runs(supplier_id) WHERE status='STARTED';
CREATE TABLE stock_snapshots (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 run_id uuid NOT NULL REFERENCES sync_runs(id),
 source_product_id uuid NOT NULL REFERENCES source_products(id),
 quantity integer CHECK(quantity >= 0),
 price_idr bigint CHECK(price_idr >= 0),
 price_usd numeric(12,2) CHECK(price_usd >= 0),
 availability text NOT NULL CHECK(availability IN ('AVAILABLE','SOLD_OUT','UNKNOWN')),
 parser_version text NOT NULL,
 source_message_id bigint,
 observed_at timestamptz NOT NULL,
 UNIQUE(run_id,source_product_id),
 CHECK ((availability='AVAILABLE' AND quantity IS NOT NULL AND quantity>0) OR
        (availability='SOLD_OUT' AND quantity IS NOT NULL AND quantity=0) OR availability='UNKNOWN')
);
CREATE INDEX snapshots_product_time ON stock_snapshots(source_product_id,observed_at DESC);
CREATE TABLE catalog_products (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 source_product_id uuid NOT NULL UNIQUE REFERENCES source_products(id),
 display_name text NOT NULL,
 approval_status text NOT NULL DEFAULT 'PENDING' CHECK(approval_status IN ('PENDING','APPROVED','BLOCKED')),
 approval_ref text,
 display_price_idr bigint CHECK(display_price_idr >= 0),
 sell_price_xtr integer CHECK(sell_price_xtr > 0),
 enabled boolean NOT NULL DEFAULT false,
 CHECK(approval_status <> 'APPROVED' OR NULLIF(btrim(approval_ref),'') IS NOT NULL),
 CONSTRAINT catalog_enabled_requires_approval CHECK(NOT enabled OR approval_status='APPROVED')
);
CREATE TABLE restock_events (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 product_id uuid NOT NULL REFERENCES source_products(id),
 snapshot_id uuid NOT NULL UNIQUE REFERENCES stock_snapshots(id),
 old_qty int NOT NULL CHECK(old_qty=0),
 new_qty int NOT NULL CHECK(new_qty>0),
 delivery_state text NOT NULL DEFAULT 'PENDING' CHECK(delivery_state IN ('PENDING','SENT','FAILED')),
 attempts int NOT NULL DEFAULT 0 CHECK(attempts>=0),
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE users (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 telegram_user_id bigint UNIQUE,
 auth_subject text UNIQUE,
 role text NOT NULL DEFAULT 'BUYER' CHECK(role IN ('BUYER','OPERATOR','OWNER')),
 created_at timestamptz NOT NULL DEFAULT now(),
 CHECK(telegram_user_id IS NOT NULL OR auth_subject IS NOT NULL)
);
CREATE TABLE orders (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 order_no text NOT NULL UNIQUE,
 buyer_id uuid NOT NULL REFERENCES users(id),
 status text NOT NULL DEFAULT 'PENDING_STOCK' CHECK(status IN ('PENDING_STOCK','WAITING_PAYMENT','PAID','PROCESSING','COMPLETED','EXPIRED','CANCELLED','PAYMENT_REVIEW','REFUND_PENDING','REFUNDED')),
 total_xtr integer NOT NULL CHECK(total_xtr>0),
 confirmation_expires_at timestamptz,
 payment_expires_at timestamptz,
 confirmed_by uuid REFERENCES users(id),
 created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX orders_status_date ON orders(status,created_at DESC);
CREATE TABLE order_items (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 order_id uuid NOT NULL REFERENCES orders(id),
 catalog_product_id uuid NOT NULL REFERENCES catalog_products(id),
 quantity int NOT NULL CHECK(quantity>0),
 unit_price_xtr int NOT NULL CHECK(unit_price_xtr>0),
 cost_snapshot_idr bigint CHECK(cost_snapshot_idr>=0)
);
CREATE TABLE payment_events (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 order_id uuid NOT NULL REFERENCES orders(id),
 event_type text NOT NULL CHECK(event_type IN ('SUCCESSFUL_PAYMENT','REFUND_CONFIRMED','REVIEW')),
 provider_event_id text NOT NULL UNIQUE,
 currency text NOT NULL CHECK(currency='XTR'),
 amount int NOT NULL CHECK(amount>0),
 provider_charge_id text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX pay_once ON payment_events(provider_charge_id) WHERE event_type='SUCCESSFUL_PAYMENT';
CREATE UNIQUE INDEX refund_once ON payment_events(provider_charge_id) WHERE event_type='REFUND_CONFIRMED';
CREATE UNIQUE INDEX one_success_per_order ON payment_events(order_id) WHERE event_type='SUCCESSFUL_PAYMENT';
CREATE TABLE order_status_history (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 order_id uuid NOT NULL REFERENCES orders(id),
 new_status text NOT NULL,
 reason_code text,
 actor_id uuid REFERENCES users(id),
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE audit_log (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 actor_id uuid REFERENCES users(id),
 order_id uuid REFERENCES orders(id),
 action text NOT NULL,
 metadata jsonb NOT NULL DEFAULT '{}',
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE purchase_requests (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 telegram_user_id bigint NOT NULL,
 telegram_message_id bigint NOT NULL,
 catalog_product_id uuid NOT NULL REFERENCES catalog_products(id),
 product_name text NOT NULL,
 product_description text,
 quantity integer NOT NULL CHECK(quantity > 0),
 unit_price_idr bigint NOT NULL CHECK(unit_price_idr > 0),
 total_idr bigint NOT NULL CHECK(total_idr = quantity * unit_price_idr),
 stock_debited boolean NOT NULL DEFAULT false,
 status text NOT NULL DEFAULT 'QUOTED' CHECK(status IN ('QUOTED','WAITING_PAYMENT','PAYMENT_REVIEW','REJECTED','PAID','CANCELLED')),
 created_at timestamptz NOT NULL DEFAULT now(),
 paid_at timestamptz,
 payment_reference text,
 proof_message_id bigint,
 proof_received_at timestamptz,
 proof_media_type text CHECK (proof_media_type IN ('image/png','image/jpeg','application/pdf')),
 proof_data bytea,
 rejected_at timestamptz,
 rejection_reason text CHECK (rejection_reason IS NULL OR length(rejection_reason) <= 500),
 approved_by_admin_id bigint,
 fulfillment_message_id bigint,
 fulfilled_at timestamptz,
 CHECK ((proof_message_id IS NULL) = (proof_received_at IS NULL)),
 CHECK ((proof_media_type IS NULL) = (proof_data IS NULL)),
 CHECK ((fulfillment_message_id IS NULL) = (fulfilled_at IS NULL)),
 CHECK (status <> 'PAID' OR (paid_at IS NOT NULL AND NULLIF(btrim(payment_reference),'') IS NOT NULL)),
 UNIQUE(telegram_user_id, telegram_message_id)
);
CREATE INDEX purchase_requests_created_at ON purchase_requests(created_at DESC);
CREATE UNIQUE INDEX purchase_requests_payment_reference ON purchase_requests(payment_reference) WHERE payment_reference IS NOT NULL;
CREATE TABLE purchase_delivery_events (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 purchase_request_id uuid NOT NULL REFERENCES purchase_requests(id),
 revision integer NOT NULL CHECK(revision > 0),
 recipient_telegram_id bigint NOT NULL,
 telegram_message_id bigint NOT NULL,
 credentials_encrypted bytea NOT NULL,
 message_encrypted bytea NOT NULL,
 sent_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(purchase_request_id,revision),
 UNIQUE(purchase_request_id,telegram_message_id)
);
CREATE INDEX purchase_delivery_events_request_time ON purchase_delivery_events(purchase_request_id,sent_at DESC);
CREATE TABLE qris_asset (
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
 media_type text NOT NULL CHECK(media_type IN ('image/png','image/jpeg')),
 image_data bytea NOT NULL,
 uploaded_at timestamptz NOT NULL DEFAULT now()
);
-- Use DB transaction/row lock + app-level state machine to enforce order transitions,
-- verified total = SUM(quantity*unit_price_xtr), cross-supplier snapshot consistency,
-- matching charge id and eligibility; do not rely on CHECK alone.
-- On restart: reconcile a stranded STARTED row under advisory lock before next run.
COMMIT;
