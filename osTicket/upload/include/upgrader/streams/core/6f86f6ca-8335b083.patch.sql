/**
 * @signature 6f86f6ca9d84ce53d72bf99e5d579860
 * @version v1.18.5
 * @title Create webhook table
 */

CREATE TABLE IF NOT EXISTS `%TABLE_PREFIX%webhook` (
  `id` int(11) unsigned NOT NULL AUTO_INCREMENT,
  `status` tinyint(1) unsigned NOT NULL DEFAULT '1',
  `name` varchar(255) NOT NULL DEFAULT '',
  `url` varchar(2048) NOT NULL,
  `method` varchar(8) NOT NULL DEFAULT 'POST',
  `headers` text,
  `created` datetime NOT NULL,
  `updated` datetime NOT NULL ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `status` (`status`)
) DEFAULT CHARSET=utf8;

-- Finished with patch
UPDATE `%TABLE_PREFIX%config`
    SET `value` = '8335b083faec391766bad3f53b958937'
    WHERE `key` = 'schema_signature' AND `namespace` = 'core';