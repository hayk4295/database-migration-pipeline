CREATE TABLE items_checked (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
INSERT INTO items_checked (id, name) SELECT id, name FROM items;
DROP TABLE items;
ALTER TABLE items_checked RENAME TO items;
