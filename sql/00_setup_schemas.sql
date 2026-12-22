-- creates the schemas and landing volume for the quote_to_arr catalog
-- The catalog itself is created in Catalog Explorer before running this file
-- Safe to run more than once 

-- bronze 
create schema if not exists quote_to_arr.bronze
    comment 'Source data loaded exactly as received'; 

-- silver
create schema if not exists quote_to_arr.silver
    comment 'Typed, standardized, and checked data';

-- gold
create schema if not exists quote_to_arr.gold
    comment 'Dimensions, facts, and reporting views';

-- ops
create schema if not exists quote_to_arr.ops
    comment 'App usage events and access assignments';

-- landing
create volume if not exists quote_to_arr.bronze.landing
    comment 'CSV files that stand in for CRM, billing, and finance extracts';

-- app usage events: one row per app view opened, written by the app
-- IF NOT EXISTS keeps existing events when this file is run again
create table if not exists quote_to_arr.ops.app_usage_events (
    event_at timestamp not null comment 'When the view was opened (UTC)',
    session_id string not null comment 'Streamlit session that opened the view',
    user_hash string not null comment 'SHA-256 hash of the signed-in user, never the email',
    app_view string not null comment 'App view that was opened',
    action string not null comment 'What the user did, such as open'
)
comment 'App usage events written by the Quote to ARR app';

-- region access: one row per user and region, read by gold.vw_my_region_arr
-- Rows are added at run time and are never committed
create table if not exists quote_to_arr.ops.user_region_access (
    user_email string not null comment 'Email of the signed-in user',
    region string not null comment 'Region the user can see: Central, East, or West'
)
comment 'Regions each user can see. The app identity has no access to this table';
