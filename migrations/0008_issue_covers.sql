-- ComicVine's list call now returns image.super_url and name. Store the
-- resolved cover URL; img_broken.png sentinels are stored as null.
alter table cv.issue add column cover_url text;
