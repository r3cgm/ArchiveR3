# ArchiveR3

Back up folders to storage you don't trust. Each folder goes into one encrypted file that you can keep on a USB drive, a NAS or a mounted cloud drive. ArchiveR3 copies only what changed, checks backups against the originals, and restores them.

```
your folder  ->  rsync  ->  ext4  ->  LUKS2 encryption  ->  photos.luks
```

It's plain Linux underneath: LUKS, ext4 and rsync. You can open your backups with standard tools, even without ArchiveR3.

## Install

You need Linux, Python 3.10 or newer, and root through `sudo`.

```sh
sudo apt install cryptsetup e2fsprogs rsync pipx
pipx install git+https://github.com/r3cgm/ArchiveR3
```

## Set up

```sh
mkdir -p ~/.config
curl -o ~/.config/archiver3.ini https://raw.githubusercontent.com/r3cgm/ArchiveR3/main/archiver3.example.ini
(umask 077; head -c 32 /dev/urandom | base64 > ~/.config/archiver3.key)
```

Edit `archiver3.ini`: set `backup_dir` and list your folders. **Keep a copy of the key somewhere else.** Without it, nobody can open the backups, including you.

## Use

```sh
archiver3 check                     # is everything in place?
archiver3 backup                    # every folder; asks before creating a container
archiver3 backup --dry-run photos   # show what would change
archiver3 verify                    # compare backups with the originals
archiver3 restore photos ~/restored
archiver3 mount photos              # browse a backup, read-only
archiver3 unmount
archiver3 status
```

For a scheduled run, add `--yes`: `archiver3 --yes backup`.

## What it takes care of

- **Your passphrase** never appears on a command line or on screen.
- **An emptied folder** doesn't empty its backup, and neither does a run that would delete more than `max_delete` files.
- **A damaged backup** is reported and left alone. It is never reformatted.
- **Verify** compares contents with SHA3-256. It tells a file you edited from a file that went bad, and re-reads the longest-unchecked files first.

Containers are sparse: a new one takes little space until files go in. Some cloud drives don't support that and will store the full size.

## Security keys

A container can also be opened with a FIDO2 key such as a YubiKey. Enroll it once, then set `unlock = token` in the configuration. This route hasn't been tested with a real key yet.

```sh
sudo systemd-cryptenroll --fido2-device=auto /path/to/photos.luks
```

## Coming from version 1

Version 1 (2014, Python 2, TrueCrypt containers) is under the tag [`v1`](../../tree/v1). Version 2 doesn't read its containers, but cryptsetup does, so you can copy the files out:

```sh
sudo cryptsetup open --type tcrypt old.archive old
sudo mount -o ro /dev/mapper/old /mnt
```

## Test

```sh
python3 -m unittest tests.test_units        # quick, runs anywhere
sudo python3 -m unittest tests.test_luks    # real encrypted containers, Linux
```

## License

[MIT](LICENSE). As with any backup tool, test a restore before you rely on it.
