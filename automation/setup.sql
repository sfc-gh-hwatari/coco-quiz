-- CoCo 復習クイズ: Snowflake side setup (run as the automation owner; its DEFAULT_ROLE must own or use these).
-- Secrets hold real values, so create them in a Snowsight worksheet, never in this file.

CREATE DATABASE IF NOT EXISTS COCO_QUIZ_DB COMMENT = 'coco-quiz: daily review quiz automation (network rule, secrets)';
CREATE SCHEMA IF NOT EXISTS COCO_QUIZ_DB.CONFIG;

-- Read-only HTTPS egress for release-note feeds and fact-checking against public docs.
CREATE OR REPLACE NETWORK RULE COCO_QUIZ_DB.CONFIG.QUIZ_FEEDS_EGRESS
  MODE = EGRESS
  TYPE = HOST_PORT
  VALUE_LIST = (
    'docs.snowflake.com', 'other-docs.snowflake.com', 'www.snowflake.com', 'quickstarts.snowflake.com',
    'aws.amazon.com', 'docs.aws.amazon.com',
    'cloud.google.com', 'docs.cloud.google.com',
    'www.microsoft.com', 'learn.microsoft.com', 'azure.microsoft.com', 'techcommunity.microsoft.com',
    'docs.databricks.com', 'www.databricks.com',
    'docs.github.com', 'iceberg.apache.org', 'spark.apache.org', 'docs.getdbt.com', 'help.tableau.com', 'docs.streamlit.io'
  )
  COMMENT = 'coco-quiz: public release notes and documentation (HTTPS read)';

CREATE OR REPLACE EXTERNAL ACCESS INTEGRATION COCO_QUIZ_FEEDS_EAI
  ALLOWED_NETWORK_RULES = (COCO_QUIZ_DB.CONFIG.QUIZ_FEEDS_EGRESS)
  ENABLED = TRUE
  COMMENT = 'coco-quiz: release notes and public docs for the COCO_QUIZ_DAILY automation';

-- Secrets (values entered by hand in Snowsight):
-- CREATE OR REPLACE SECRET COCO_QUIZ_DB.CONFIG.GITHUB_PAT
--   TYPE = PASSWORD USERNAME = 'git' PASSWORD = '<fine-grained PAT: coco-quiz only, Contents read/write>';
-- CREATE OR REPLACE SECRET COCO_QUIZ_DB.CONFIG.QUIZ_PASSPHRASE
--   TYPE = GENERIC_STRING SECRET_STRING = '<12+ characters; also kept in a password manager>';
-- CREATE OR REPLACE SECRET COCO_QUIZ_DB.CONFIG.QUIZ_DENYLIST
--   TYPE = GENERIC_STRING SECRET_STRING = '<customer, person and project names, one per line>';
-- Rotating QUIZ_PASSPHRASE makes publish.py refuse to run (crypto.json no longer matches) until data is re-keyed.
