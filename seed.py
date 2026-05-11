import sqlite3

DB_PATH = "instance/rc_reserve.db"

conn = sqlite3.connect(DB_PATH)
conn.execute("PRAGMA foreign_keys = OFF")
cur = conn.cursor()

cur.execute("""
            CREATE TABLE reservations_new
            (
                id         INTEGER     NOT NULL,
                team_id    INTEGER     NOT NULL,
                task_id    INTEGER     NOT NULL,
                start_time DATETIME    NOT NULL,
                status     VARCHAR(20) NOT NULL,
                notes      TEXT,
                created_at DATETIME,
                created_by VARCHAR(128),
                PRIMARY KEY (id),
                FOREIGN KEY (team_id) REFERENCES teams (id),
                FOREIGN KEY (task_id) REFERENCES tasks (id)
            )
            """)

cur.execute("INSERT INTO reservations_new SELECT * FROM reservations")
count = cur.execute("SELECT COUNT(*) FROM reservations_new").fetchone()[0]
print(f"Migrated {count} rows")

cur.execute("DROP TABLE reservations")
cur.execute("ALTER TABLE reservations_new RENAME TO reservations")

cur.execute("""
            CREATE UNIQUE INDEX uq_team_task_slot
                ON reservations (team_id, task_id, start_time) WHERE status = 'confirmed'
            """)
cur.execute("""
            CREATE UNIQUE INDEX uq_team_slot
                ON reservations (team_id, start_time) WHERE status = 'confirmed'
            """)

conn.commit()
conn.execute("PRAGMA foreign_keys = ON")

cur.execute("SELECT name, sql FROM sqlite_master WHERE type='index' AND tbl_name='reservations'")
for row in cur.fetchall():
    print(row[0], "-", row[1])

conn.close()
print("Done")