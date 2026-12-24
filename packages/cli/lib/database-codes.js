'use strict';
// Problems of the server itself keep their own code; every other refusal is about the names of the databases.

const SERVER_CODES = new Set(['DATABASE_DRIVER_UNAVAILABLE', 'PGVECTOR_MISSING', 'PGVECTOR_NOT_ENABLED']);

function databaseCode(error) {
  return SERVER_CODES.has(error) ? error : 'DATABASE_TARGET_REFUSED';
}

module.exports = { databaseCode };
