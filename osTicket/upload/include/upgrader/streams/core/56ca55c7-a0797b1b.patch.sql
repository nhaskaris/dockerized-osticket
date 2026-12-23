/**
 * @signature a0797b1b0e2e0b2bfa02c6386cc2538a
 * @version v1.18.5
 * @title Repair the webhook table of upgraded sites
 *
 * The first webhook patch made `event` and `is_active`, but the code reads
 * `status`, `method` and `headers`, so webhooks could not be saved on sites
 * that got the table from the upgrader. Each step only runs where it is
 * needed: on a table that is already right, nothing changes.
 */

CREATE TABLE IF NOT EXISTS `%TABLE_PREFIX%webhook` (
  `id` int(11) unsigned NOT NULL AUTO_INCREMENT,
  `status` tinyint(1) unsigned NOT NULL DEFAULT '1',
  `name` varchar(255) NOT NULL DEFAULT '',
  `url` varchar(2048) NOT NULL,
  `method` varchar(8) NOT NULL DEFAULT 'POST',
  `headers` text,
  `timeout` int(10) unsigned NOT NULL DEFAULT '10',
  `topic_ids` text,
  `max_retries` tinyint(3) unsigned NOT NULL DEFAULT '3',
  `event_new_ticket` tinyint(1) unsigned NOT NULL DEFAULT '0',
  `event_ticket_closed` tinyint(1) unsigned NOT NULL DEFAULT '0',
  `event_staff_reply` tinyint(1) unsigned NOT NULL DEFAULT '0',
  `event_client_reply` tinyint(1) unsigned NOT NULL DEFAULT '0',
  `event_staff_note` tinyint(1) unsigned NOT NULL DEFAULT '0',
  `created` datetime NOT NULL,
  `updated` datetime NOT NULL ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `status` (`status`)
) DEFAULT CHARSET=utf8;

SET @s = (SELECT IF(COUNT(*) = 0,
    'ALTER TABLE `%TABLE_PREFIX%webhook` ADD `status` tinyint(1) unsigned NOT NULL DEFAULT ''1'' AFTER `id`',
    'DO 0') FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = '%TABLE_PREFIX%webhook' AND COLUMN_NAME = 'status');
PREPARE s FROM @s;
EXECUTE s;

-- Rows of the old shape: keep whether they were active, and give them the usual timeout
SET @s = (SELECT IF(COUNT(*) > 0,
    'UPDATE `%TABLE_PREFIX%webhook` SET `status` = `is_active`, `timeout` = IF(`timeout` = 0, 10, `timeout`)',
    'DO 0') FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = '%TABLE_PREFIX%webhook' AND COLUMN_NAME = 'is_active');
PREPARE s FROM @s;
EXECUTE s;

SET @s = (SELECT IF(COUNT(*) > 0,
    'ALTER TABLE `%TABLE_PREFIX%webhook` DROP `is_active`',
    'DO 0') FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = '%TABLE_PREFIX%webhook' AND COLUMN_NAME = 'is_active');
PREPARE s FROM @s;
EXECUTE s;

SET @s = (SELECT IF(COUNT(*) > 0,
    'ALTER TABLE `%TABLE_PREFIX%webhook` DROP `event`',
    'DO 0') FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = '%TABLE_PREFIX%webhook' AND COLUMN_NAME = 'event');
PREPARE s FROM @s;
EXECUTE s;

SET @s = (SELECT IF(COUNT(*) = 0,
    'ALTER TABLE `%TABLE_PREFIX%webhook` ADD `method` varchar(8) NOT NULL DEFAULT ''POST'' AFTER `url`',
    'DO 0') FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = '%TABLE_PREFIX%webhook' AND COLUMN_NAME = 'method');
PREPARE s FROM @s;
EXECUTE s;

SET @s = (SELECT IF(COUNT(*) = 0,
    'ALTER TABLE `%TABLE_PREFIX%webhook` ADD `headers` text AFTER `method`',
    'DO 0') FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = '%TABLE_PREFIX%webhook' AND COLUMN_NAME = 'headers');
PREPARE s FROM @s;
EXECUTE s;

ALTER TABLE `%TABLE_PREFIX%webhook`
    MODIFY `name` varchar(255) NOT NULL DEFAULT '',
    MODIFY `url` varchar(2048) NOT NULL,
    MODIFY `timeout` int(10) unsigned NOT NULL DEFAULT '10',
    MODIFY `updated` datetime NOT NULL ON UPDATE CURRENT_TIMESTAMP;

SET @s = (SELECT IF(COUNT(*) = 0,
    'ALTER TABLE `%TABLE_PREFIX%webhook` ADD KEY `status` (`status`)',
    'DO 0') FROM information_schema.STATISTICS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = '%TABLE_PREFIX%webhook' AND INDEX_NAME = 'status');
PREPARE s FROM @s;
EXECUTE s;

UPDATE `%TABLE_PREFIX%config`
    SET `value` = 'a0797b1b0e2e0b2bfa02c6386cc2538a'
    WHERE `key` = 'schema_signature' AND `namespace` = 'core';
