# SPDX-License-Identifier: AGPL-3.0-only
"""The one error of backup and restore: a closed code, never a path, a key or a driver message."""
from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType


class BackupError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


# What the owner reads for the codes that concern the key or the state of an encrypted backup.
KEY_MESSAGES: Mapping[str, str] = MappingProxyType({
    "BACKUP_KEY_REFUSED": "This passphrase or recovery key does not open the backup. PADOS keeps no copy of either: "
                          "without one of them the backup cannot be read by anyone, including PADOS.",
    "BACKUP_HAS_NO_RECOVERY_KEY": "This backup was made without a recovery key. Only its passphrase opens it.",
    "RECOVERY_KEY_MISTYPED": "The recovery key has a typing mistake. Compare each group of four characters.",
    "BACKUP_KEY_AREA_DAMAGED": "The part of the file that holds the wrapped keys is damaged. Use another copy.",
    "BACKUP_DAMAGED_OR_INCOMPLETE": "The backup was changed, is damaged or ends too early. Use another copy.",
    "BACKUP_KEY_REQUIRED": "This backup is encrypted: give its passphrase at the terminal, or with "
                           "--passphrase-file or --passphrase-fd.",
    "BACKUP_FORMAT_NOT_SUPPORTED": "This backup was made by a newer PADOS. Use that version to restore it.",
    "PASSPHRASE_TOO_SHORT": "Use at least 12 characters, for example five or more random words.",
    "PASSPHRASES_DIFFER": "The two entries were different. Nothing was written.",
    "PASSPHRASE_NEEDS_A_TERMINAL": "There is no terminal to type at. Use --passphrase-file or --passphrase-fd.",
    "KEY_SOURCE_NOT_READABLE": "The file or descriptor with the key cannot be read.",
    "KEY_SOURCE_NOT_UTF8": "The file with the key is not UTF-8 text.",
    "KEY_SOURCE_NOT_ONE_LINE": "The file with the key must hold exactly one line.",
    "ENCRYPT_NOT_REQUESTED": "A key was given without --encrypt. Nothing was written.",
    "RECOVERY_KEY_FILE_NOT_NEW": "--recovery-key-file must name a new file in an existing directory.",
    "RECOVERY_KEY_NOT_WRITTEN": "The backup is complete and its passphrase opens it, but the recovery key could not be "
                                "written. Make a new backup if you need one.",
    "BACKUP_NAME_NOT_ALLOWED_ON_WINDOWS": "A file in this backup has a name with : or \\, which Windows cannot store. "
                                          "Restore it on Linux or macOS, or rename the file there and back up again.",
    "BACKUP_DATABASE_NAME_NOT_SUPPORTED": "Backups support database names of small letters, digits and _ only. Nothing "
                                          "was written. Rename the database, or use pg_dump for it.",
    "SERVICES_RUNNING": "PADOS is running, or something holds its port and does not answer. Stop it first (pados down): "
                        "a change during the backup would leave parts that do not match.",
    "RESTORE_PATHS_NOT_UPDATED": "The restored databases could not be pointed at the restored files. Nothing was kept.",
    "BACKUP_TOO_MANY_FILES": "There are too many files for one encrypted backup. Nothing was saved. Try --without-projects.",
    "BACKUP_FOLDER_NAME": "The name of a data folder has a character that a backup cannot restore. Nothing was saved. Rename the folder.",
    "BACKUP_PATH_NOT_SUPPORTED": "PostgreSQL cannot read the name of the folder for temporary files. Set TEMP to a folder with "
                                 "plain letters and try again.",
    "BACKUP_BUSY": "Another program changes or moves this backup now. Try again when it is done.",
    "COLD_STORAGE_NAMES_COLLIDE": "The disk for cold storage cannot keep every name of this backup, for example two names that differ "
                                  "only in capital letters. Nothing was moved. Use a disk with another file system, or an encrypted "
                                  "backup, which is one file. / 冷儲存磁碟無法保留這份備份的所有檔名，例如只有大小寫不同的兩個檔名。"
                                  "沒有移動任何資料。請改用其他檔案系統的磁碟，或使用加密備份（只有一個檔案）。",
    "COLD_STORAGE_CANNOT_CONFIRM": "The folder for cold storage cannot confirm that a new backup stays there after a power failure, so nothing "
                                   "was moved. Windows cannot ask this of a network drive. Use a disk of this computer, or copy the backup "
                                   "yourself, check the copy (pados backup --verify PLACE) and keep the original until then. / 冷儲存資料夾無法確認新備份在斷電後"
                                   "仍會保留，因此沒有移動任何資料。Windows 無法對網路磁碟做這項確認。請改用這台電腦的磁碟，或自行複製備份並檢查"
                                   "複本（pados backup --verify 位置），檢查完成前請保留原本的備份。",
    "COLD_STORAGE_OTHERS_MAY_READ": "This place does not keep files private: other people who can open it may be able to read this backup, which "
                                    "is not encrypted. For such a place use an encrypted backup (pados backup --encrypt). / 這個位置無法限制檔案權限："
                                    "能開啟它的其他人可能讀得到這份未加密的備份。這類位置請使用加密備份（pados backup --encrypt）。",
    "STORAGE_PLAN_CHANGED": "something changed since the preview: a file, or whether the place for cold storage keeps files private. Make a new "
                            "preview and look at it. / 預覽之後有變動：檔案，或冷儲存位置能否限制檔案權限。請重新預覽並查看內容。",
    "BACKUP_OF_THE_WAY_BACK": "The last update made this backup, and PADOS needs it here to go back to the version before. It can be moved after "
                              "the next update. If you want one in cold storage now, make a copy yourself. / 這份備份是上次更新時建立的，PADOS 需要它留在"
                              "這裡才能回到前一個版本。下次更新後就可以移動。若現在就想在冷儲存保留一份，請自行複製。",
    "BACKUP_WITHOUT_PLACES": "This backup is of an early PADOS and does not say where its files lay. Its databases would go on naming the original "
                             "files, so PADOS does not start to use it by itself. Take it out beside your data: pados restore --from BACKUP "
                             "--suffix old --files-to NEW-FOLDER. docs/operations/BACKUP_RESTORE.md (Restore, 6) says how to go on. / 這份備份由早期的 "
                             "PADOS 建立，沒有記錄檔案原本的位置。還原後的資料庫仍會指向原本的檔案，因此 PADOS 不會自動改用它。請先在旁邊取出：pados restore --from 備份 "
                             "--suffix old --files-to 新資料夾。後續步驟請見 docs/operations/BACKUP_RESTORE.md（Restore 第 6 點）。",
    "RESTORED_COPY_NOT_USABLE": "The copy was restored but this PADOS cannot use it: it was made by a newer version. PADOS goes on "
                                "using what it used before. Install the newer version first.",
    "RESTORED_COPY_NOT_MIGRATED": "The copy was restored but could not be brought up to this version. PADOS goes on using what it "
                                  "used before.",
    "RESTORE_TARGETS_REQUIRED": "Give --suffix and --files-to, or --activate.",
    "NOTHING_TO_SWITCH_BACK": "No restored copy was activated here, so there is nothing to go back to.",
    "BACKUP_OF_OTHER_DATABASES": "This backup was made from databases with other names. Use pados restore for it.",
    "DISK_FULL": "There is no space left. Nothing incomplete was kept; free some space and run it again.",
    "RECOVERY_KEY_NEEDS_A_TERMINAL": "There is no terminal to show the recovery key on. Use --recovery-key-file.",
})
