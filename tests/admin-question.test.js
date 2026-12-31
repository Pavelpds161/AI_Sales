import test from 'node:test';
import assert from 'node:assert/strict';
import { submitAdminQuestion } from '../api/index.js';

test('saves a question for the selected client', async () => {
  let statement, values;
  const result = await submitAdminQuestion({ client_id: '42', question: '  Вопрос о документах  ' }, async (sql, params) => {
    statement = sql;
    values = params;
    return { rows: [{ id: 7 }] };
  });
  assert.match(statement, /INSERT INTO ai_sales\.admin_questions/);
  assert.deepEqual(values, [42, 'Вопрос о документах']);
  assert.deepEqual(result, { id: 8 });
});

test('rejects an empty question without writing to the database', async () => {
  await assert.rejects(submitAdminQuestion({ client_id: 42, question: '  ' }, () => {
    throw new Error('Database was called');
  }), /Введите вопрос/);
});

test('rejects a missing client', async () => {
  await assert.rejects(submitAdminQuestion({ question: 'Где договор?' }, () => {
    throw new Error('Database was called');
  }), /Выберите клиента/);
});

test('rejects questions over 5000 characters', async () => {
  await assert.rejects(submitAdminQuestion({ client_id: 42, question: 'а'.repeat(5001) }, () => {
    throw new Error('Database was called');
  }), /5000/);
});
