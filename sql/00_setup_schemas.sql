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
