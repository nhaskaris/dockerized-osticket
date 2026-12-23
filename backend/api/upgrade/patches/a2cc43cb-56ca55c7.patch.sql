/**
 * @signature a2cc43cb13f0a52b0b3fdaf8fddb6720
 * @version v1.18.5
 * @title Correct the webhook schema signature
 *
 * a2cc43cb was published as the signature for the webhook retries schema,
 * but it is not the md5 of install-mysql.sql, which made fresh installs fail.
 * Installs that already applied that patch move to the correct signature.
 */

UPDATE `%TABLE_PREFIX%config`
    SET `value` = '56ca55c713cc1a3db43a23036408f74d'
    WHERE `key` = 'schema_signature' AND `namespace` = 'core';
