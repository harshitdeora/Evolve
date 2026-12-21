import { DatabaseSync } from 'node:sqlite';

// Checkpoints and original input can contain sensitive data. The caller owns the file.
export class CheckpointStore {
  constructor(path) {
    if (!path || path === ':memory:') throw new Error('A durable SQLite path is required');
    this.db = new DatabaseSync(path);
    this.db.exec(`CREATE TABLE IF NOT EXISTS evolve_runs (
      id TEXT PRIMARY KEY, input TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS evolve_checkpoints (
      seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL,
      checkpoint_id TEXT NOT NULL UNIQUE, body TEXT NOT NULL,
      FOREIGN KEY (run_id) REFERENCES evolve_runs(id)
    );`);
  }

  create(runId, input) {
    const json = JSON.stringify(input);
    if (typeof json !== 'string') throw new Error('Input must be JSON serializable');
    this.db.prepare('INSERT INTO evolve_runs (id, input) VALUES (?, ?)').run(runId, json);
  }

  input(runId) {
    const row = this.db.prepare('SELECT input FROM evolve_runs WHERE id = ?').get(runId);
    if (!row) throw new Error(`Unknown run: ${runId}`);
    return JSON.parse(row.input);
  }

  async put(runId, checkpoint) {
    if (!checkpoint?.id) throw new Error('Omega checkpoint is missing its id');
    this.db.prepare('INSERT INTO evolve_checkpoints (run_id, checkpoint_id, body) VALUES (?, ?, ?)')
      .run(runId, checkpoint.id, JSON.stringify(checkpoint));
  }

  latest(runId) {
    const row = this.db.prepare('SELECT body FROM evolve_checkpoints WHERE run_id = ? ORDER BY seq DESC LIMIT 1').get(runId);
    return row ? JSON.parse(row.body) : undefined;
  }

  close() { this.db.close(); }
}
