-- Schema of ManhuaScraper 0.3.x (database version 0), used to test the upgrade.
CREATE TABLE series (
	id INTEGER NOT NULL, 
	source VARCHAR(64) NOT NULL, 
	source_id VARCHAR(255) NOT NULL, 
	title VARCHAR(500) NOT NULL, 
	url VARCHAR(1000), 
	cover_url VARCHAR(1000), 
	description TEXT, 
	authors JSON NOT NULL, 
	artists JSON NOT NULL, 
	genres JSON NOT NULL, 
	alt_titles JSON NOT NULL, 
	status VARCHAR(9) NOT NULL, 
	monitored BOOLEAN NOT NULL, 
	folder VARCHAR(1000), 
	added_at DATETIME NOT NULL, 
	last_checked_at DATETIME, 
	PRIMARY KEY (id), 
	UNIQUE (source, source_id)
);
CREATE INDEX ix_series_source ON series (source);
CREATE TABLE chapters (
	id INTEGER NOT NULL, 
	series_id INTEGER NOT NULL, 
	source_chapter_id VARCHAR(255) NOT NULL, 
	number FLOAT NOT NULL, 
	title VARCHAR(500), 
	url VARCHAR(1000), 
	published_at DATETIME, 
	locked BOOLEAN NOT NULL, 
	discovered_at DATETIME NOT NULL, 
	state VARCHAR(11) NOT NULL, 
	queued_at DATETIME, 
	file_path VARCHAR(1000), 
	page_count INTEGER, 
	error TEXT, 
	PRIMARY KEY (id), 
	UNIQUE (series_id, source_chapter_id), 
	FOREIGN KEY(series_id) REFERENCES series (id) ON DELETE CASCADE
);
CREATE INDEX ix_chapters_series_id ON chapters (series_id);
CREATE INDEX ix_chapters_number ON chapters (number);
CREATE INDEX ix_chapters_state ON chapters (state);
CREATE TABLE events (
	id INTEGER NOT NULL, 
	at DATETIME NOT NULL, 
	level VARCHAR(16) NOT NULL, 
	kind VARCHAR(32) NOT NULL, 
	series_id INTEGER, 
	chapter_id INTEGER, 
	message TEXT NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(series_id) REFERENCES series (id) ON DELETE SET NULL, 
	FOREIGN KEY(chapter_id) REFERENCES chapters (id) ON DELETE SET NULL
);
CREATE INDEX ix_events_at ON events (at);
CREATE INDEX ix_events_series_id ON events (series_id);
