import discord
from discord import app_commands
from discord.ui import Button, View, Modal, TextInput
from discord.ext import commands
import aiohttp
from bs4 import BeautifulSoup
import aiosqlite
import sqlite3
import json
import re
import os
from datetime import datetime, date
from typing import List, Dict, Optional
from enum import Enum

# ==================== CONFIGURATION ====================

# Verification System Config
GUILD_ROLES = {
    "SCAR": 1427165973177438239,
    "THRONE": 1427166138923749376,
    "CRUEL": 1427166287473152020,
    "VANAHEIM": 1427166170661912576,
    "RESOLUTION": 1427166337393754133,
    "Ultra Run Express": 1427166421401604179,
    "ALTER": 1427166503828197478,
    "GOAT": 1427166533339185234,
    "MISFIT": 1427166573772275733,
    "R3VENANT": 1427166604713656452,
    "REVENANCE": 1427166646232940586,
    "LUMINARY": 1427166708598046861,
    "ELITE": 1427166745818300520,
    "HERO": 1427166775337812040,
    "VILLAIN": 1427166825229062297,
    "DRACUL": 1427166856904708096,
    "TYRANTS": 1427166891415437383,
    "ETERNAL MONARCHS": 1427168128412160074,
    "POLEMIC": 1427168367634288661,
    "ACTIUM": 1427168327830343751,
    "CONSTELLO": 1427168279335669780,
    "RESONATE": 1427285946990198785,
}

FALLBACK_ROLE_ID = 1427185190978981949
VERIFIED_ROLE_ID = 1424952278296825980
VERIFICATION_LOG_CHANNEL_ID = 1424962071165931622

# Ticket System Config
POINTS_FILE = "points.json"
DB_FILE = "bot.db"
HELPER_ROLE_NAME = "Helper"
TICKET_LOG_CHANNEL_ID = 1422519093541474334  # Your specified channel for ticket logs
REFERENCE_CATEGORY_ID = 1426323234093269002  # Reference category for positioning

# Authorized roles that can complete/cancel tickets and award points
AUTHORIZED_ROLE_IDS = [
    1426198764519034880, 1418230916194500780, 1418230677979136080,
    1424971725891965031, 1418235672896078026
]

PURPOSES = [
    "Ultra Speaker",
    "Ultra Weeklies",
    "Ultra Dailies",
    "Temple Shrine",
    "Grim Challenge",
    "Spamming",
]


class PurposeName(str, Enum):
    ultra_speaker = "Ultra Speaker"
    ultra_weeklies = "Ultra Weeklies"
    ultra_dailies = "Ultra Dailies"
    temple_shrine = "Temple Shrine"
    grim_challenge = "Grim Challenge"
    spamming = "Spamming"


# Cooldown tracker for ticket completion
completion_cooldowns: Dict[int, tuple] = {}

# ==================== BOT INITIALIZATION ====================

intents = discord.Intents.default()
intents.message_content = True
intents.members = True

ALLOWED_MENTIONS = discord.AllowedMentions(everyone=False,
                                           users=True,
                                           roles=False,
                                           replied_user=False)

client = commands.Bot(command_prefix="!",
                      intents=intents,
                      allowed_mentions=ALLOWED_MENTIONS)
tree = client.tree

# ==================== POINTS SYSTEM ====================


def load_points() -> Dict[str, int]:
    if not os.path.exists(POINTS_FILE):
        data = {p: 1 for p in PURPOSES}
        with open(POINTS_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        return data
    with open(POINTS_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def save_points(points: Dict[str, int]) -> None:
    with open(POINTS_FILE, "w", encoding="utf-8") as f:
        json.dump(points, f, indent=2)


POINTS = load_points()


# ==================== DATABASE FUNCTIONS ====================
async def init_db():
    async with aiosqlite.connect(DB_FILE) as db:
        # Verification tables
        await db.execute('''
            CREATE TABLE IF NOT EXISTS verified_users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                aqw_username TEXT,
                guild_name TEXT,
                role_id INTEGER,
                verified_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')

        # Ticket system tables
        await db.executescript("""
            CREATE TABLE IF NOT EXISTS helper_points (
                user_id INTEGER PRIMARY KEY,
                points  INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS tickets (
                ticket_id      INTEGER PRIMARY KEY AUTOINCREMENT,
                channel_id     INTEGER UNIQUE,
                guild_id       INTEGER,
                requester_id   INTEGER,
                requester_name TEXT,
                purpose        TEXT,
                ign            TEXT,
                server         TEXT,
                room           TEXT,
                opened_at      TEXT,
                closed_at      TEXT,
                status         TEXT CHECK (status IN ('open','completed','cancelled')) NOT NULL
            );

            CREATE TABLE IF NOT EXISTS ticket_helpers (
                ticket_id      INTEGER,
                helper_id      INTEGER,
                points_awarded INTEGER,
                PRIMARY KEY (ticket_id, helper_id)
            );

            CREATE TABLE IF NOT EXISTS config (
                key   TEXT PRIMARY KEY,
                value TEXT
            );
        """)

        # Warnings table
        await db.execute('''
            CREATE TABLE IF NOT EXISTS warnings (
                warning_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                warned_by INTEGER NOT NULL,
                reason TEXT,
                warned_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')

        # Migration: Add category_id and description columns if they don't exist
        async with db.execute("PRAGMA table_info(tickets)") as cursor:
            columns = await cursor.fetchall()
            column_names = [col[1] for col in columns]

            if 'category_id' not in column_names:
                await db.execute(
                    "ALTER TABLE tickets ADD COLUMN category_id INTEGER")
                print("Migration: Added category_id column to tickets table")

            if 'description' not in column_names:
                await db.execute(
                    "ALTER TABLE tickets ADD COLUMN description TEXT")
                print("Migration: Added description column to tickets table")

        await db.commit()


# ==================== VERIFICATION SYSTEM FUNCTIONS ====================


def normalize_guild_name(guild_name):
    if not guild_name:
        return ""
    return ' '.join(guild_name.lower().split())


def is_user_verified(user_id):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM verified_users WHERE user_id = ?',
                   (user_id, ))
    result = cursor.fetchone()
    conn.close()
    return result is not None


def store_verified_user(user_id, username, aqw_username, guild_name, role_id):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute(
        'INSERT OR REPLACE INTO verified_users (user_id, username, aqw_username, guild_name, role_id) VALUES (?, ?, ?, ?, ?)',
        (user_id, username, aqw_username, guild_name, role_id))
    conn.commit()
    conn.close()


async def get_guild_from_aqw(username):
    url = f"https://account.aq.com/CharPage?id={username}"
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                    url, timeout=aiohttp.ClientTimeout(total=10)) as response:
                if response.status == 200:
                    html = await response.text()
                    if "Not Found!" in html or "Character not found" in html:
                        return None
                    guild_match = re.search(r'guild=([^&"\']+)', html)
                    if guild_match:
                        guild_name = guild_match.group(1)
                        guild_name = guild_name.replace('%20', ' ')
                        guild_name = guild_name.strip()
                        return guild_name
                    return "No Guild"
                else:
                    return None
    except Exception as e:
        print(f"Error scraping AQW page: {e}")
        return None


# ==================== WARNING SYSTEM FUNCTIONS ====================

async def add_warning(user_id: int, warned_by: int, reason: str = None):
    """Add a warning to a user"""
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "INSERT INTO warnings (user_id, warned_by, reason) VALUES (?, ?, ?)",
            (user_id, warned_by, reason)
        )
        await db.commit()


async def get_warning_count(user_id: int) -> int:
    """Get total warning count for a user"""
    async with aiosqlite.connect(DB_FILE) as db:
        async with db.execute(
            "SELECT COUNT(*) FROM warnings WHERE user_id = ?",
            (user_id,)
        ) as cursor:
            result = await cursor.fetchone()
            return result[0] if result else 0


async def get_all_warnings():
    """Get all warnings grouped by user"""
    async with aiosqlite.connect(DB_FILE) as db:
        async with db.execute("""
            SELECT user_id, COUNT(*) as warning_count, MAX(warned_at) as last_warned
            FROM warnings
            GROUP BY user_id
            ORDER BY warning_count DESC, last_warned DESC
        """) as cursor:
            return await cursor.fetchall()


async def check_ticket_ban(user_id: int) -> tuple[bool, str]:
    """Check if user is banned from creating tickets (3+ warnings within 3 days)
    Returns (is_banned, reason)"""
    from datetime import datetime, timedelta
    
    async with aiosqlite.connect(DB_FILE) as db:
        async with db.execute(
            "SELECT COUNT(*) FROM warnings WHERE user_id = ?",
            (user_id,)
        ) as cursor:
            result = await cursor.fetchone()
            total_warnings = result[0] if result else 0
        
        if total_warnings >= 3:
            async with db.execute(
                "SELECT warned_at FROM warnings WHERE user_id = ? ORDER BY warned_at DESC LIMIT 1",
                (user_id,)
            ) as cursor:
                result = await cursor.fetchone()
                if result:
                    last_warning = datetime.fromisoformat(result[0])
                    three_days_ago = datetime.now() - timedelta(days=3)
                    
                    if last_warning > three_days_ago:
                        days_remaining = 3 - (datetime.now() - last_warning).days
                        return (True, f"You have {total_warnings} warnings and cannot create tickets for {days_remaining} more day(s).")
    
    return (False, "")


# ==================== TICKET SYSTEM FUNCTIONS ====================


def slugify(text: str) -> str:
    text = text.lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text[:80] if text else "ticket"


def get_helper_role(guild: discord.Guild) -> Optional[discord.Role]:
    return discord.utils.get(guild.roles, name=HELPER_ROLE_NAME)


def has_authorized_role(member: discord.Member) -> bool:
    """Check if member has any of the authorized roles"""
    if not isinstance(member, discord.Member):
        return False
    return any(role.id in AUTHORIZED_ROLE_IDS for role in member.roles)


async def get_ticket_log_channel(
        guild: discord.Guild) -> Optional[discord.TextChannel]:
    try:
        channel = guild.get_channel(TICKET_LOG_CHANNEL_ID)
        if channel is None:
            channel = await guild.fetch_channel(TICKET_LOG_CHANNEL_ID)
        return channel
    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
        return None


async def insert_ticket(channel_id: int,
                        guild_id: int,
                        requester_id: int,
                        requester_name: str,
                        purpose: str,
                        ign: str,
                        server: str,
                        room: str,
                        category_id: Optional[int] = None,
                        description: str = ""):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "INSERT INTO tickets (channel_id,category_id,guild_id,requester_id,requester_name,purpose,ign,server,room,description,opened_at,status) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (channel_id, category_id, guild_id, requester_id,
             requester_name, purpose, ign, server, room, description,
             datetime.utcnow().isoformat(), "open"))
        await db.commit()


async def get_ticket_by_channel(channel_id: int) -> Optional[dict]:
    async with aiosqlite.connect(DB_FILE) as db:
        async with db.execute(
                "SELECT ticket_id,category_id,guild_id,requester_id,requester_name,purpose,ign,server,room,description,opened_at,closed_at,status "
                "FROM tickets WHERE channel_id=?", (channel_id, )) as cur:
            row = await cur.fetchone()
    if not row:
        return None
    keys = [
        "ticket_id", "category_id", "guild_id", "requester_id",
        "requester_name", "purpose", "ign", "server", "room", "description",
        "opened_at", "closed_at", "status"
    ]
    return dict(zip(keys, row))


async def close_ticket(channel_id: int, status: str):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "UPDATE tickets SET status=?, closed_at=? WHERE channel_id=?",
            (status, datetime.utcnow().isoformat(), channel_id))
        await db.commit()


async def add_points(user_id: int, points: int):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "INSERT INTO helper_points (user_id, points) VALUES (?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET points = points + excluded.points",
            (user_id, points))
        await db.commit()


async def insert_ticket_helpers(ticket_id: int, helpers: List[int],
                                points_each: int):
    async with aiosqlite.connect(DB_FILE) as db:
        for h in set(helpers):
            await db.execute(
                "INSERT OR REPLACE INTO ticket_helpers (ticket_id, helper_id, points_awarded) VALUES (?,?,?)",
                (ticket_id, h, points_each))
        await db.commit()


async def user_has_open_ticket(guild_id: int, user_id: int) -> bool:
    async with aiosqlite.connect(DB_FILE) as db:
        async with db.execute(
                "SELECT channel_id FROM tickets WHERE guild_id=? AND requester_id=? AND status='open' LIMIT 1",
            (guild_id, user_id)) as cur:
            row = await cur.fetchone()

    if not row:
        return False

    channel_id = row[0]
    try:
        ch = client.get_channel(channel_id)
        if ch is None:
            ch = await client.fetch_channel(channel_id)
    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
        await close_ticket(channel_id, "cancelled")
        return False

    return True


# ==================== VERIFICATION UI ====================


class VerificationModal(Modal, title="AQW Verification"):
    aqw_username = TextInput(label="AQW Username",
                             placeholder="Enter your AQW character name...",
                             required=True,
                             max_length=50)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        username = self.aqw_username.value.strip()

        is_admin = False
        if isinstance(interaction.user, discord.Member):
            is_admin = interaction.user.guild_permissions.administrator

        if not is_admin and is_user_verified(interaction.user.id):
            await interaction.followup.send("You have already been verified!",
                                            ephemeral=True)
            return

        guild_name = await get_guild_from_aqw(username)

        if guild_name is None:
            await interaction.followup.send(
                "Couldn't find character, please verify again and put your real username.",
                ephemeral=True)
            return

        normalized_scraped_guild = normalize_guild_name(guild_name)
        role_id = FALLBACK_ROLE_ID
        matched_guild_key = None

        for guild_key, guild_role_id in GUILD_ROLES.items():
            if normalize_guild_name(guild_key) == normalized_scraped_guild:
                role_id = guild_role_id
                matched_guild_key = guild_key
                break

        try:
            if not interaction.guild:
                await interaction.followup.send(
                    "❌ This command can only be used in a server.",
                    ephemeral=True)
                return

            if not isinstance(interaction.user, discord.Member):
                await interaction.followup.send(
                    "❌ Unable to assign roles. Please try again.",
                    ephemeral=True)
                return

            guild_role = interaction.guild.get_role(role_id)
            verified_role = interaction.guild.get_role(VERIFIED_ROLE_ID)

            roles_to_add = []
            if guild_role:
                roles_to_add.append(guild_role)
            if verified_role:
                roles_to_add.append(verified_role)

            if roles_to_add:
                await interaction.user.add_roles(*roles_to_add)
                store_verified_user(interaction.user.id, str(interaction.user),
                                    username, guild_name, role_id)

                try:
                    await interaction.user.edit(nick=username)
                except discord.Forbidden:
                    print(
                        f"Cannot change nickname for {interaction.user} - insufficient permissions"
                    )
                except Exception as e:
                    print(f"Error changing nickname: {e}")

                try:
                    log_channel = interaction.guild.get_channel(
                        VERIFICATION_LOG_CHANNEL_ID)
                    if log_channel and hasattr(log_channel, 'send'):
                        logo_file = discord.File("assets/logo.png",
                                                 filename="logo.png")
                        log_embed = discord.Embed(
                            title="**Verification Complete**",
                            color=discord.Color.green())
                        log_embed.add_field(
                            name="**Verified User:**",
                            value=f"{interaction.user.mention}",
                            inline=False)
                        log_embed.add_field(name="**AQW Username:**",
                                            value=username,
                                            inline=False)
                        log_embed.add_field(name="**User:**",
                                            value=interaction.user.mention,
                                            inline=False)

                        roles_text = ""
                        if guild_role:
                            roles_text += f"{guild_role.mention}\n"
                        if verified_role:
                            roles_text += f"{verified_role.mention}"

                        log_embed.add_field(name="**Role Added:**",
                                            value=roles_text or "Unknown Role",
                                            inline=False)
                        log_embed.set_thumbnail(url="attachment://logo.png")
                        await log_channel.send(file=logo_file, embed=log_embed)
                except Exception as e:
                    print(f"Error sending verification log: {e}")

                if matched_guild_key:
                    await interaction.followup.send(
                        f"✅ Successfully verified! Welcome, **{username}**!\nYou've been assigned the **{guild_role.name if guild_role else 'guild'}** role based on your guild: **{guild_name}**",
                        ephemeral=True)
                else:
                    await interaction.followup.send(
                        f"✅ Successfully verified! Welcome, **{username}**!\nYou've been assigned the default role as your guild (**{guild_name}**)",
                        ephemeral=True)
            else:
                await interaction.followup.send(
                    f"⚠️ Role not found on this server. Please contact an administrator.\nGuild detected: **{guild_name}**",
                    ephemeral=True)
        except Exception as e:
            await interaction.followup.send(
                f"❌ Error assigning role: {str(e)}", ephemeral=True)


class VerificationView(View):

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Verify",
                       style=discord.ButtonStyle.primary,
                       custom_id="verify_button")
    async def verify_button(self, interaction: discord.Interaction,
                            button: Button):
        modal = VerificationModal()
        await interaction.response.send_modal(modal)


# ==================== ITEM CATEGORY UI ====================


class ItemCategoryView(View):

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Weapons",
                       style=discord.ButtonStyle.primary,
                       custom_id="items_weapons")
    async def weapons_button(self, interaction: discord.Interaction,
                             button: Button):
        weapons_embed = discord.Embed(
            title="🗡️ All Available Weapons",
            description=
            ("[All Available Swords](http://aqwwiki.wikidot.com/search-items-by-tag/parent/Swords/tags/-rare%20-pseudo-rare%20-seasonal%20%20-specialoffer%20-legend%20-_index%20-_redirect/perPage/250/order/title)\n\n"
             "[All Available Axes](http://aqwwiki.wikidot.com/search-items-by-tag/parent/Axes/tags/-rare%20-pseudo-rare%20-seasonal%20%20-legend%20-specialoffer%20-_index%20-_redirect/perPage/250/order/title)\n\n"
             "[All Available Daggers](http://aqwwiki.wikidot.com/search-items-by-tag/parent/Daggers/tags/-rare%20-pseudo-rare%20-seasonal%20%20-legend%20-specialoffer%20-_index%20-_redirect/perPage/250/order/title)\n\n"
             "[All Available Gauntlets](http://aqwwiki.wikidot.com/search-items-by-tag/parent/Gauntlets/tags/-rare%20-pseudo-rare%20-seasonal%20%20-legend%20-specialoffer%20-_index%20-_redirect/perPage/250/order/title)\n\n"
             "[All Available Bows](http://aqwwiki.wikidot.com/search-items-by-tag/parent/Bows/tags/-rare%20-pseudo-rare%20-seasonal%20%20-legend%20-specialoffer%20-_index%20-_redirect/perPage/250/order/title)\n\n"
             "[All Available Whips](http://aqwwiki.wikidot.com/search-items-by-tag/parent/Whips/tags/-rare%20-pseudo-rare%20-seasonal%20%20-legend%20-specialoffer%20-_index%20-_redirect/perPage/250/order/title)\n\n"
             "[All Available Maces](http://aqwwiki.wikidot.com/search-items-by-tag/parent/Maces/tags/-rare%20-pseudo-rare%20-seasonal%20%20-legend%20-specialoffer%20-_index%20-_redirect/perPage/250/order/title)\n\n"
             "[All Available Guns](http://aqwwiki.wikidot.com/search-items-by-tag/parent/Guns/tags/-rare%20-pseudo-rare%20-seasonal%20%20-legend%20-specialoffer%20-_index%20-_redirect/perPage/250/order/title)\n\n"
             "[All Available Staffs](http://aqwwiki.wikidot.com/search-items-by-tag/parent/Staffs/tags/-rare%20-pseudo-rare%20-seasonal%20%20-legend%20-specialoffer%20-_index%20-_redirect/perPage/250/order/title)\n\n"
             "[All Available Wands](http://aqwwiki.wikidot.com/search-items-by-tag/parent/Wands/tags/-rare%20-pseudo-rare%20-seasonal%20%20-legend%20-specialoffer%20-_index%20-_redirect/perPage/250/order/title)"
             ),
            color=discord.Color.gold())
        await interaction.response.send_message(embed=weapons_embed,
                                                ephemeral=True)

    @discord.ui.button(label="Helm",
                       style=discord.ButtonStyle.primary,
                       custom_id="items_helm")
    async def helm_button(self, interaction: discord.Interaction,
                          button: Button):
        await interaction.response.send_message("⛑️ Helm category selected!",
                                                ephemeral=True)

    @discord.ui.button(label="Armor",
                       style=discord.ButtonStyle.primary,
                       custom_id="items_armor")
    async def armor_button(self, interaction: discord.Interaction,
                           button: Button):
        await interaction.response.send_message("🛡️ Armor category selected!",
                                                ephemeral=True)

    @discord.ui.button(label="Cape",
                       style=discord.ButtonStyle.primary,
                       custom_id="items_cape")
    async def cape_button(self, interaction: discord.Interaction,
                          button: Button):
        await interaction.response.send_message("🧥 Cape category selected!",
                                                ephemeral=True)

    @discord.ui.button(label="Ground",
                       style=discord.ButtonStyle.primary,
                       custom_id="items_ground")
    async def ground_button(self, interaction: discord.Interaction,
                            button: Button):
        await interaction.response.send_message("🌍 Ground category selected!",
                                                ephemeral=True)

    @discord.ui.button(label="Seasonal",
                       style=discord.ButtonStyle.secondary,
                       custom_id="items_seasonal")
    async def seasonal_button(self, interaction: discord.Interaction,
                              button: Button):
        await interaction.response.send_message(
            "🎄 Seasonal category selected!", ephemeral=True)


# ==================== TICKET SYSTEM UI ====================


class CreateTicketView(discord.ui.View):

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Create Ticket",
                       style=discord.ButtonStyle.primary,
                       custom_id="create_ticket_btn")
    async def create_ticket_button(self, interaction: discord.Interaction,
                                   button: discord.ui.Button):
        await interaction.response.send_message(
            "Select a purpose for your ticket:",
            view=PurposeSelectView(),
            ephemeral=True)


class PurposeSelect(discord.ui.Select):

    def __init__(self):
        options = [discord.SelectOption(label=p, value=p) for p in PURPOSES]
        super().__init__(placeholder="Choose purpose…",
                         min_values=1,
                         max_values=1,
                         options=options,
                         custom_id="purpose_select")

    async def callback(self, interaction: discord.Interaction):
        chosen = self.values[0]
        try:
            await interaction.response.send_modal(TicketDetailsModal(chosen))
        except Exception as e:
            import traceback
            traceback.print_exc()
            if interaction.response.is_done():
                await interaction.followup.send(f"Error opening form: `{e}`",
                                                ephemeral=True)
            else:
                await interaction.response.send_message(
                    f"Error opening form: `{e}`", ephemeral=True)


class PurposeSelectView(discord.ui.View):

    def __init__(self):
        super().__init__(timeout=120)
        self.add_item(PurposeSelect())


class TicketDetailsModal(discord.ui.Modal, title="Enter Ticket Details"):

    def __init__(self, purpose: str):
        super().__init__()
        self.purpose = purpose
        self.ign = discord.ui.TextInput(label="IGN",
                                        placeholder="Your in-game name",
                                        max_length=64,
                                        required=True)
        self.server = discord.ui.TextInput(label="Server",
                                           placeholder="e.g., Artix, Twilly…",
                                           max_length=64,
                                           required=True)
        self.room = discord.ui.TextInput(
            label="Rooms",
            placeholder=
            "One per line, e.g.\nultranulgath-1022\nultranulgath-1023",
            style=discord.TextStyle.long,
            max_length=1000,
            required=True)
        self.description = discord.ui.TextInput(
            label="Description",
            placeholder="Describe your issue or request...",
            style=discord.TextStyle.long,
            max_length=1000,
            required=False)
        self.add_item(self.ign)
        self.add_item(self.server)
        self.add_item(self.room)
        self.add_item(self.description)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        # Check if user is banned from creating tickets due to warnings
        is_banned, ban_reason = await check_ticket_ban(interaction.user.id)
        if is_banned:
            return await interaction.followup.send(
                f"⚠️ {ban_reason}",
                ephemeral=True
            )

        guild = interaction.guild
        helper_role = get_helper_role(guild)
        if helper_role is None:
            return await interaction.followup.send(
                f"I couldn't find a role named `{HELPER_ROLE_NAME}`. Please create it, then try again.",
                ephemeral=True)

        ign = self.ign.value.strip()
        server = self.server.value.strip()
        room = self.room.value.strip()
        description = self.description.value.strip()
        room_display = f"```\n{room}\n```" if "\n" in room else f"`{room}`"

        chan_name = f"{slugify(self.purpose)}-{slugify(interaction.user.name)}"
        bot_member = guild.get_member(client.user.id)

        overwrites = {
            guild.default_role:
            discord.PermissionOverwrite(view_channel=False),
            helper_role:
            discord.PermissionOverwrite(view_channel=True,
                                        read_message_history=True,
                                        send_messages=True),
            interaction.user:
            discord.PermissionOverwrite(view_channel=True,
                                        read_message_history=True,
                                        send_messages=True),
        }
        if bot_member:
            overwrites[bot_member] = discord.PermissionOverwrite(
                view_channel=True,
                read_message_history=True,
                send_messages=True,
                embed_links=True,
                attach_files=True,
                manage_messages=True,
                manage_channels=True,
                mention_everyone=True)

        category_name = f"Tickets - {self.purpose}"
        position = None

        try:
            reference_category = guild.get_channel(REFERENCE_CATEGORY_ID)
            if reference_category is None:
                reference_category = await guild.fetch_channel(
                    REFERENCE_CATEGORY_ID)
            if reference_category and isinstance(reference_category,
                                                 discord.CategoryChannel):
                position = reference_category.position
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            pass

        category = None
        try:
            category = await guild.create_category(
                name=category_name,
                overwrites=overwrites,
                position=position,
                reason=f"Ticket category created for {interaction.user}")
        except discord.Forbidden:
            return await interaction.followup.send(
                "I don't have permission to create categories.",
                ephemeral=True)
        except discord.HTTPException as e:
            return await interaction.followup.send(
                f"Failed to create category: {e}", ephemeral=True)

        try:
            channel = await guild.create_text_channel(chan_name,
                                                      category=category,
                                                      reason="Ticket created")
        except discord.Forbidden:
            if category:
                try:
                    await category.delete(reason="Channel creation failed")
                except:
                    pass
            return await interaction.followup.send(
                "I don't have permission to create channels.", ephemeral=True)

        await insert_ticket(channel.id, guild.id, interaction.user.id,
                            str(interaction.user), self.purpose, ign, server,
                            room, category.id if category else None,
                            description)

        embed = discord.Embed(
            title=f"Ticket — {self.purpose}",
            color=discord.Color.blurple(),
            description=
            (f"**Requester:** {interaction.user.mention}\n"
             f"**IGN:** `{ign}`\n"
             f"**Server:** `{server}`\n"
             f"**Room(s):** {room_display}\n"
             f"**Description:** {description}\n\n"
             f"Helpers with the `{HELPER_ROLE_NAME}` role can join here to assist.\n"
             f"Mods: use **Complete Ticket** to award points."))

        view = TicketActionsView()
        allowed_once = discord.AllowedMentions(everyone=False,
                                               users=False,
                                               roles=[helper_role])

        try:
            await channel.send(content=helper_role.mention,
                               embed=embed,
                               view=view,
                               allowed_mentions=allowed_once)
        except discord.Forbidden:
            txt = (
                f"{helper_role.mention}\n"
                f"**Ticket — {self.purpose}**\n"
                f"Requester: {interaction.user.mention}\n"
                f"IGN: `{ign}`\nServer: `{server}`\nRoom(s): {room_display}\n"
                f"Description: {description}\n\n"
                f"Helpers with the `{HELPER_ROLE_NAME}` role can join here to assist.\n"
                f"Mods: use **Complete Ticket** to award points.")
            await channel.send(content=txt,
                               view=view,
                               allowed_mentions=allowed_once)
        except Exception as e:
            await interaction.followup.send(
                f"Couldn't post in the ticket channel: `{e}`", ephemeral=True)
            return

        await interaction.followup.send(
            f"Your ticket is created: {channel.mention}", ephemeral=True)


class TicketActionsView(discord.ui.View):

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Cancel",
                       style=discord.ButtonStyle.secondary,
                       custom_id="ticket_cancel_btn")
    async def cancel_ticket(self, interaction: discord.Interaction,
                            button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        ticket = await get_ticket_by_channel(interaction.channel.id)
        if not ticket:
            return await interaction.followup.send("Not a ticket channel.",
                                                   ephemeral=True)

        is_requester = (ticket["requester_id"] == interaction.user.id)
        is_authorized = has_authorized_role(interaction.user) if isinstance(
            interaction.user, discord.Member) else False

        if not (is_requester or is_authorized):
            return await interaction.followup.send(
                "Only the requester or authorized roles can cancel.",
                ephemeral=True)

        await close_ticket(interaction.channel.id, "cancelled")
        await interaction.followup.send("Ticket cancelled. Deleting channel…",
                                        ephemeral=True)
        await log_and_delete(interaction.channel,
                             ticket,
                             completed=False,
                             helpers=[],
                             cancelled_by=interaction.user)

    @discord.ui.button(label="Complete Ticket",
                       style=discord.ButtonStyle.success,
                       custom_id="ticket_complete_btn")
    async def complete_ticket(self, interaction: discord.Interaction,
                              button: discord.ui.Button):
        try:
            ticket = await get_ticket_by_channel(interaction.channel.id)
            if not ticket or ticket["status"] != "open":
                return await interaction.response.send_message(
                    "This ticket is not open.", ephemeral=True)

            is_requester = (ticket["requester_id"] == interaction.user.id)
            is_authorized = has_authorized_role(
                interaction.user) if isinstance(interaction.user,
                                                discord.Member) else False

            # If requester clicks, mark as complete (message only)
            if is_requester and not is_authorized:
                await interaction.response.send_message(
                    "Please mention all the helpers.", ephemeral=True)
                try:
                    await interaction.channel.send(
                        "✅ **This ticket is marked as complete by the requester, wait for mod/admin to finalize this ticket.**",
                        allowed_mentions=discord.AllowedMentions(
                            users=False, roles=False, everyone=False))
                except:
                    pass
                return

            # If non-authorized role clicks
            if not is_authorized:
                return await interaction.response.send_message(
                    "Mention mo mods/admin", ephemeral=True)

            # Authorized role can complete
            channel_id = interaction.channel.id
            now = datetime.utcnow().timestamp()

            if channel_id in completion_cooldowns:
                other_user_id, cooldown_time = completion_cooldowns[channel_id]
                if now - cooldown_time < 60:
                    time_left = int(60 - (now - cooldown_time))
                    other_user = f"<@{other_user_id}>"
                    return await interaction.response.send_message(
                        f"{other_user} is already completing this ticket. Please wait {time_left} seconds.",
                        ephemeral=True)

            completion_cooldowns[channel_id] = (interaction.user.id, now)

            try:
                await interaction.channel.send(
                    f"🔄 {interaction.user.mention} has initiated ticket completion. Finalizing selection...",
                    allowed_mentions=discord.AllowedMentions(users=True,
                                                             roles=False,
                                                             everyone=False))
            except:
                pass

            # User select with profile pictures
            class HelperUserSelect(discord.ui.UserSelect):

                def __init__(self):
                    super().__init__(
                        placeholder="Select helpers (type to search)",
                        min_values=1,
                        max_values=25)

                async def callback(self, inter: discord.Interaction):
                    selected_users = self.values
                    selected_ids = [u.id for u in selected_users]

                    # Remove bots and requester from selection
                    requester_id = ticket["requester_id"]
                    valid_ids = [
                        uid for uid, u in zip(selected_ids, selected_users)
                        if not u.bot and uid != requester_id
                    ]

                    if not valid_ids:
                        return await inter.response.send_message(
                            "Please select valid helpers (not bots or requester).",
                            ephemeral=True)

                    # Show confirmation buttons
                    purpose = ticket["purpose"]
                    points_each = POINTS.get(purpose, 1)
                    helper_mentions = " ".join(
                        [f"<@{hid}>" for hid in valid_ids])

                    class ConfirmView(discord.ui.View):

                        def __init__(self):
                            super().__init__(timeout=60)

                        @discord.ui.button(label="Confirm",
                                           style=discord.ButtonStyle.success)
                        async def confirm_button(
                                self, confirm_inter: discord.Interaction,
                                confirm_btn: discord.ui.Button):
                            await close_ticket(channel_id, "completed")

                            for hid in valid_ids:
                                await add_points(hid, points_each)
                            await insert_ticket_helpers(
                                ticket["ticket_id"], valid_ids, points_each)

                            try:
                                await confirm_inter.response.send_message(
                                    f"✅ Ticket completed! {helper_mentions} earned **{points_each}** pts each.",
                                    allowed_mentions=discord.AllowedMentions(
                                        users=True,
                                        roles=False,
                                        everyone=False))
                            except:
                                await confirm_inter.channel.send(
                                    f"✅ Ticket completed! {helper_mentions} earned **{points_each}** pts each.",
                                    allowed_mentions=discord.AllowedMentions(
                                        users=True,
                                        roles=False,
                                        everyone=False))

                            if channel_id in completion_cooldowns:
                                del completion_cooldowns[channel_id]

                            await log_and_delete(confirm_inter.channel,
                                                 ticket,
                                                 completed=True,
                                                 helpers=valid_ids)

                        @discord.ui.button(label="Cancel",
                                           style=discord.ButtonStyle.danger)
                        async def cancel_button(
                                self, cancel_inter: discord.Interaction,
                                cancel_btn: discord.ui.Button):
                            if channel_id in completion_cooldowns:
                                del completion_cooldowns[channel_id]
                            await cancel_inter.response.send_message(
                                "Ticket completion cancelled.", ephemeral=True)

                    confirm_view = ConfirmView()
                    await inter.response.send_message(
                        f"Award **{points_each}** pts each to: {helper_mentions}?",
                        view=confirm_view,
                        ephemeral=True,
                        allowed_mentions=discord.AllowedMentions(
                            users=True, roles=False, everyone=False))

            view_select = discord.ui.View(timeout=120)
            view_select.add_item(HelperUserSelect())
            await interaction.response.send_message(
                "Select the helpers who assisted (you can type their names):",
                view=view_select,
                ephemeral=True)

        except Exception as e:
            import traceback
            traceback.print_exc()
            await interaction.response.send_message(f"Error: {e}",
                                                    ephemeral=True)
            if interaction.channel.id in completion_cooldowns:
                del completion_cooldowns[interaction.channel.id]


async def log_and_delete(channel: discord.TextChannel,
                         ticket: dict,
                         completed: bool,
                         helpers: List[int],
                         cancelled_by: Optional[discord.User] = None):
    guild = channel.guild
    modlog = await get_ticket_log_channel(guild)

    if modlog:
        try:
            color = discord.Color.green(
            ) if completed else discord.Color.orange()
            title = "Ticket Completed" if completed else "Ticket Cancelled"
            embed = discord.Embed(title=title,
                                  color=color,
                                  timestamp=datetime.utcnow())

            requester = guild.get_member(ticket["requester_id"])
            embed.add_field(
                name="Requester",
                value=
                f"{requester.mention if requester else 'Unknown'} (`{ticket['requester_id']}`)",
                inline=False)
            embed.add_field(name="Purpose",
                            value=ticket["purpose"],
                            inline=True)
            embed.add_field(name="IGN", value=ticket["ign"], inline=True)
            embed.add_field(name="Server", value=ticket["server"], inline=True)

            room_val = ticket.get("room", "N/A")
            if len(room_val) > 1024:
                room_lines = room_val.split('\n')
                room_val = '\n'.join(room_lines[:20])
                if len(room_lines) > 20:
                    room_val += f"\n... ({len(room_lines)-20} more)"
            embed.add_field(name="Room(s)",
                            value=room_val[:1024],
                            inline=False)

            desc_val = ticket.get("description", "")
            if desc_val:
                embed.add_field(name="Description",
                                value=desc_val[:1024],
                                inline=False)

            if completed and helpers:
                purpose = ticket["purpose"]
                points = POINTS.get(purpose, 1)
                helper_mentions = ", ".join([f"<@{hid}>" for hid in helpers])
                embed.add_field(name="Helpers",
                                value=helper_mentions,
                                inline=False)
                embed.add_field(name="Points Awarded",
                                value=f"{points} each",
                                inline=True)
            elif cancelled_by:
                embed.add_field(name="Cancelled By",
                                value=cancelled_by.mention,
                                inline=False)

            await modlog.send(embed=embed,
                              allowed_mentions=discord.AllowedMentions(
                                  users=False, roles=False, everyone=False))
        except Exception as e:
            print(f"Error sending log to modlog: {e}")

    try:
        await channel.delete(reason="Ticket closed")
    except discord.Forbidden:
        overwrites = channel.overwrites
        overwrites[channel.guild.default_role] = discord.PermissionOverwrite(
            view_channel=False, send_messages=False)
        await channel.edit(overwrites=overwrites,
                           reason="Closing ticket (no delete perms)")

    category_id = ticket.get('category_id')
    if category_id:
        try:
            category = guild.get_channel(category_id)
            if category is None:
                category = await guild.fetch_channel(category_id)
            if category and isinstance(category, discord.CategoryChannel):
                await category.delete(reason="Ticket category cleanup")
        except (discord.NotFound, discord.Forbidden,
                discord.HTTPException) as e:
            print(f"Failed to delete category {category_id}: {e}")


# ==================== SLASH COMMANDS ====================


# Verification Commands
@tree.command(name="setup-panel-verification",
              description="Setup the verification panel (Admin only)")
@app_commands.checks.has_permissions(administrator=True)
async def setup_panel(interaction: discord.Interaction):
    welcome_gif = discord.File("attached_assets/welcome2_1760447204238.gif",
                               filename="welcome.gif")
    gif_embed = discord.Embed(color=discord.Color.gold())
    gif_embed.set_image(url="attachment://welcome.gif")

    welcome_embed = discord.Embed(
        title="Welcome to Adventure Quest PH!",
        description=
        ("We're thrilled to have you join our tambayan! ❤️\n\n"
         "Please take a moment to:\n"
         "🔹 Read the **Server Rules** at <#1418243159221076059>\n"
         "🔹 Connect your AQW username by clicking Verify\n"
         "🔹 Pick your **Roles** to access private channels at <#1418243800668569601>\n"
         "🔹 Join us in events, raids, and quests ⚔️\n"
         "🔹 Most importantly—have fun and enjoy the game! 🎮\n"
         "🔹 We live, we eat, we grind, and we never sleep. Battle on!"),
        color=discord.Color.gold())

    view = VerificationView()

    if interaction.channel and hasattr(interaction.channel, 'send'):
        await interaction.channel.send(file=welcome_gif,
                                       embeds=[gif_embed, welcome_embed],
                                       view=view)
        await interaction.response.send_message(
            "✅ Verification panel created!", ephemeral=True)
    else:
        await interaction.response.send_message(
            "❌ Cannot send messages in this channel.", ephemeral=True)


@tree.command(name="setup-all-items",
              description="Setup the all items panel (Admin only)")
@app_commands.checks.has_permissions(administrator=True)
async def setup_all_items(interaction: discord.Interaction):
    items_embed = discord.Embed(
        title="Adventure Quest Items",
        description=
        ("Browse through different item categories by clicking the buttons below:\n\n"
         "🗡️ **Weapons** - Swords, staffs, and more\n"
         "⛑️ **Helm** - Headgear and helmets\n"
         "🛡️ **Armor** - Protective gear\n"
         "🧥 **Cape** - Capes and back items\n"
         "🌍 **Ground** - Ground items\n"
         "🎄 **Seasonal** - Limited time seasonal items\n"),
        color=discord.Color.gold())

    view = ItemCategoryView()

    if interaction.channel and hasattr(interaction.channel, 'send'):
        await interaction.channel.send(embed=items_embed, view=view)
        await interaction.response.send_message("✅ All items panel created!",
                                                ephemeral=True)
    else:
        await interaction.response.send_message(
            "❌ Cannot send messages in this channel.", ephemeral=True)


# Ticket Commands
@tree.command(name="setup_ticket_panel",
              description="Post the Create Ticket panel here (mods only).")
@app_commands.checks.has_permissions(manage_messages=True)
async def setup_ticket_panel(interaction: discord.Interaction):
    welcome_gif = discord.File("attached_assets/welcome2_1760447204238.gif", filename="welcome.gif")
    gif_embed = discord.Embed(color=discord.Color.gold())
    gif_embed.set_image(url="attachment://welcome.gif")

    ticket_embed = discord.Embed(
        title="**Proseso sa pag gamit ng ating Ticketing System:**",
        description=
        ("1. Pindutin ang **\"Create Ticket\"**\n\n"
         "2. Piliin kung ano ang purpose nag pag bukas ng ticket.\n\n"
         "3. Sagutan ang mga katungan tulad ng mga sumunod:\n"
         "   * IGN (Pangalan niyo sa laro)\n"
         "   * Saang server gagawin ang ticket. Halimbawa (Artix, Twig, Yorumi atpb.)\n"
         "   * Saang Room at Room Number kung saan. Halimbawa (ultranulgath-1111)\n\n"
         "**Mga Dapat Tandaan:**\n"
         "- Mas mabuting piliin ang safiria bilang server sa mga gagawing ticket sapagkat mas madaling mkakapasok ang ating mga helpers\n"
         "- Pag pumili ng ULTRASPEAKER sa ticket laging sa SAFIRIA ang ating server sapagkat walang bugged dito.\n"
         "- Pinaka huli mas mabuting laging naka PRIVATE ROOM ang pipillin natin para walang ibang manglalaro ang makakasali sa atin at para mas maayos ang komunikasyon sa bawat isa.\n"
         "- Para sa weeklies and dailies natin for ticketing di lang isang boss per ticket kung hindi pang maramihan sa isang ticket. Pero kung isa lang talaga ang kailangan pwede naman isa lang ilagay.\n\n"
         "4. Pag na tapos ang pinapagawa sa ticket, mga requester laging E-MENTION ang ating mga helpers para mabigyan sila ng POINTS bilang pagkilala sa kanilang pagtulong.\n\n"
         "**Ibang paalala:**\n"
         "Ibahin ang pag request ng tulong para sa pang 4 man room na ticket at 7 man room na ticket.\n\n"
         "**MARAMING SALAMAT.**"),
        color=0x520a05)

    await interaction.channel.send(file=welcome_gif, embeds=[gif_embed, ticket_embed], view=CreateTicketView())
    await interaction.response.send_message(
        "Ticket panel created successfully!", ephemeral=True)


@tree.command(
    name="leaderboard",
    description="Show top 20 helpers and top 5 requesters by points.")
async def leaderboard(interaction: discord.Interaction):
    async with aiosqlite.connect(DB_FILE) as db:
        async with db.execute(
                "SELECT user_id, points FROM helper_points WHERE points > 0 ORDER BY points DESC LIMIT 20"
        ) as cur:
            helper_rows = await cur.fetchall()

        async with db.execute("""
            SELECT requester_id, COUNT(*) as ticket_count
            FROM tickets
            GROUP BY requester_id
            ORDER BY ticket_count DESC
            LIMIT 5
        """) as cur:
            requester_rows = await cur.fetchall()

    if not helper_rows and not requester_rows:
        return await interaction.response.send_message(
            "No stats available yet.", ephemeral=True)

    embed = discord.Embed(title="Leaderboard", color=discord.Color.gold())

    if helper_rows:
        lines = [
            f"**#{i}** <@{uid}> — **{pts}** pts"
            for i, (uid, pts) in enumerate(helper_rows, start=1)
        ]
        embed.add_field(name="🏆 Top 20 Helpers",
                        value="\n".join(lines),
                        inline=False)

    if requester_rows:
        lines = [
            f"**#{i}** <@{uid}> — **{count}** ticket{'s' if count != 1 else ''}"
            for i, (uid, count) in enumerate(requester_rows, start=1)
        ]
        embed.add_field(name="📋 Top 5 Requesters",
                        value="\n".join(lines),
                        inline=False)

    await interaction.response.send_message(embed=embed)


@tree.command(name="mystats",
              description="See your detailed helper and requester profile.")
async def mystats(interaction: discord.Interaction):
    uid = interaction.user.id

    async with aiosqlite.connect(DB_FILE) as db:
        async with db.execute(
                "SELECT points FROM helper_points WHERE user_id=?",
            (uid, )) as cur:
            row = await cur.fetchone()
        pts = int(row[0]) if row else 0

        async with db.execute(
                "SELECT COUNT(*) FROM helper_points WHERE points > ?",
            (pts, )) as cur:
            higher = (await cur.fetchone())[0]
        rank = higher + 1 if pts > 0 else None

        async with db.execute(
                """
            SELECT COUNT(DISTINCT th.ticket_id)
            FROM ticket_helpers th
            JOIN tickets t ON t.ticket_id = th.ticket_id
            WHERE th.helper_id = ? AND t.status='completed'
        """, (uid, )) as cur:
            helped = int((await cur.fetchone())[0] or 0)

        async with db.execute(
                "SELECT COUNT(*) FROM tickets WHERE requester_id=?",
            (uid, )) as cur:
            created = int((await cur.fetchone())[0] or 0)

        async with db.execute(
                "SELECT COUNT(*) FROM tickets WHERE status='completed'"
        ) as cur:
            total_tickets = int((await cur.fetchone())[0] or 0)

        async with db.execute(
                """
            SELECT t.purpose,
                   COUNT(DISTINCT th.ticket_id) AS joined,
                   COALESCE(SUM(th.points_awarded),0) AS pts
            FROM ticket_helpers th
            JOIN tickets t ON t.ticket_id = th.ticket_id
            WHERE th.helper_id = ? AND t.status='completed'
            GROUP BY t.purpose
            ORDER BY joined DESC, pts DESC
        """, (uid, )) as cur:
            purpose_rows = await cur.fetchall()

        async with db.execute(
                "SELECT purpose, COUNT(*) FROM tickets WHERE status='completed' GROUP BY purpose"
        ) as cur:
            totals = await cur.fetchall()
        total_by_purpose = {p: c for (p, c) in totals}

        async with db.execute(
                """
            SELECT purpose, COUNT(*) as count
            FROM tickets
            WHERE requester_id = ?
            GROUP BY purpose
            ORDER BY count DESC
        """, (uid, )) as cur:
            requester_rows = await cur.fetchall()

    if pts == 0 and helped == 0 and created == 0:
        return await interaction.response.send_message(
            "**Start helping or create a ticket to see your stats!**",
            ephemeral=True)

    user = interaction.user
    embed = discord.Embed(title="My Stats",
                          color=discord.Color.teal(),
                          timestamp=datetime.utcnow())
    embed.set_author(name=user.display_name,
                     icon_url=user.display_avatar.url
                     if user.display_avatar else discord.Embed.Empty)
    embed.set_thumbnail(url=user.display_avatar.url if user.
                        display_avatar else discord.Embed.Empty)

    points_text = f"**Points Earned:** {pts} pts"
    rank_text = f"**Leaderboard Rank:** {'#'+str(rank) if rank else '—'}"
    embed.add_field(name="Stats",
                    value=f"{points_text}\n{rank_text}",
                    inline=False)

    best_cat = None
    if purpose_rows:
        best_cat = max(purpose_rows, key=lambda r: (r[1], r[2]))[0]

    if best_cat:
        embed.add_field(name="Best Category",
                        value=f"{best_cat}",
                        inline=False)

    if total_tickets > 0:
        perc = (helped / total_tickets) * 100
        embed.add_field(
            name="Participation",
            value=
            f"You joined in **{perc:.0f}%** (**{helped} tickets**) of Cruel's help tickets.",
            inline=False)
    else:
        embed.add_field(name="Participation",
                        value="No tickets completed yet.",
                        inline=False)

    if purpose_rows:
        lines = []
        for purpose, joined, pts_p in purpose_rows:
            denom = total_by_purpose.get(purpose, 0) or 1
            pr = (joined / denom) * 100
            lines.append(
                f"• **{purpose}** — {pts_p} pts • {pr:.0f}% of {denom} tickets"
            )
        value = "\n".join(lines[:20])
        embed.add_field(name="By Purpose (Helper)", value=value, inline=False)

    if requester_rows:
        lines = []
        for purpose, count in requester_rows:
            lines.append(
                f"• **{purpose}** — {count} ticket{'s' if count != 1 else ''}")
        value = "\n".join(lines[:20])
        embed.add_field(name=f"Tickets Requested ({created} total)",
                        value=value,
                        inline=False)
    elif created > 0:
        embed.add_field(name=f"Tickets Requested ({created} total)",
                        value="No breakdown available",
                        inline=False)

    await interaction.response.send_message(embed=embed, ephemeral=True)


@tree.command(
    name="ticketstats",
    description="Show this month's ticket stats (completion rate per purpose)."
)
async def ticketstats(interaction: discord.Interaction):
    today = date.today()
    start = date(today.year, today.month, 1)
    end = date(today.year + (today.month // 12), ((today.month % 12) + 1), 1)

    lines = []
    async with aiosqlite.connect(DB_FILE) as db:
        for purpose in PURPOSES:
            async with db.execute(
                    "SELECT COUNT(*) FROM tickets WHERE purpose=? AND status IN ('open','completed','cancelled') "
                    "AND date(substr(opened_at,1,10)) >= ? AND date(substr(opened_at,1,10)) < ?",
                (purpose, start.isoformat(), end.isoformat())) as cur:
                opened = (await cur.fetchone())[0]

            async with db.execute(
                    "SELECT COUNT(*) FROM tickets WHERE purpose=? AND status='completed' AND closed_at IS NOT NULL "
                    "AND date(substr(closed_at,1,10)) >= ? AND date(substr(closed_at,1,10)) < ?",
                (purpose, start.isoformat(), end.isoformat())) as cur:
                completed = (await cur.fetchone())[0]

            rate = (completed / opened * 100) if opened > 0 else 0.0
            lines.append(
                f"**{purpose}** — Opened: {opened} | Completed: {completed} | Rate: **{rate:.1f}%**"
            )

    embed = discord.Embed(title=f"Ticket Stats — {today.strftime('%B %Y')}",
                          description="\n".join(lines)
                          if lines else "No tickets this month yet.",
                          color=discord.Color.teal())
    await interaction.response.send_message(embed=embed)


@tree.command(name="resetleaderboard",
              description="Reset helper leaderboard (mods only).")
@app_commands.checks.has_permissions(manage_messages=True)
async def resetleaderboard(interaction: discord.Interaction):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("DELETE FROM helper_points")
        await db.execute("DELETE FROM tickets")
        await db.execute("DELETE FROM ticket_helpers")
        await db.commit()
    await interaction.response.send_message(
        "Helper leaderboard and ticket request counts have been reset.")


@tree.command(name="set_points",
              description="Set point value for a purpose (mods only).")
@app_commands.describe(purpose="Which purpose to change",
                       value="New point value (integer)")
@app_commands.checks.has_permissions(manage_messages=True)
async def set_points(interaction: discord.Interaction, purpose: str,
                     value: int):
    if purpose not in PURPOSES:
        return await interaction.response.send_message(
            f"Unknown purpose. Choose one of: {', '.join(PURPOSES)}",
            ephemeral=True)
    if value < 0 or value > 1000:
        return await interaction.response.send_message(
            "Value must be between 0 and 1000.", ephemeral=True)

    POINTS[purpose] = value
    save_points(POINTS)
    await interaction.response.send_message(
        f"Updated **{purpose}** points to **{value}**.")


@tree.command(name="pointsadd",
              description="Manually add helper points (mods only).")
@app_commands.describe(member="Who to credit",
                       amount="Amount of points to add",
                       reason="Optional note for the mod log")
@app_commands.checks.has_permissions(manage_messages=True)
async def pointsadd(interaction: discord.Interaction,
                    member: discord.Member,
                    amount: int,
                    reason: Optional[str] = None):
    if amount < 1 or amount > 1000:
        return await interaction.response.send_message(
            "Amount must be between 1 and 1000.", ephemeral=True)

    await add_points(member.id, amount)
    await interaction.response.send_message(
        f"Added **{amount}** points to {member.mention}.", ephemeral=True)

    modlog = await get_ticket_log_channel(interaction.guild)
    if modlog:
        embed = discord.Embed(title="Manual Points Award",
                              color=discord.Color.orange())
        embed.add_field(name="Helper",
                        value=f"{member.mention} ({member.id})",
                        inline=False)
        embed.add_field(name="Awarded By",
                        value=interaction.user.mention,
                        inline=True)
        embed.add_field(name="Amount", value=f"**{amount}**", inline=True)
        if reason:
            embed.add_field(name="Reason", value=reason[:1024], inline=False)
        await modlog.send(embed=embed,
                          allowed_mentions=discord.AllowedMentions(
                              users=True, roles=False, everyone=False))


@tree.command(name="pointsremove",
              description="Manually remove helper points (mods only).")
@app_commands.describe(member="Who to deduct points from",
                       amount="Amount of points to remove",
                       reason="Optional note for the mod log")
@app_commands.checks.has_permissions(manage_messages=True)
async def pointsremove(interaction: discord.Interaction,
                       member: discord.Member,
                       amount: int,
                       reason: Optional[str] = None):
    if amount < 1 or amount > 1000:
        return await interaction.response.send_message(
            "Amount must be between 1 and 1000.", ephemeral=True)

    await add_points(member.id, -amount)
    await interaction.response.send_message(
        f"Removed **{amount}** points from {member.mention}.", ephemeral=True)

    modlog = await get_ticket_log_channel(interaction.guild)
    if modlog:
        embed = discord.Embed(title="Manual Points Removal",
                              color=discord.Color.dark_red())
        embed.add_field(name="Helper",
                        value=f"{member.mention} ({member.id})",
                        inline=False)
        embed.add_field(name="Removed By",
                        value=interaction.user.mention,
                        inline=True)
        embed.add_field(name="Amount", value=f"**-{amount}**", inline=True)
        if reason:
            embed.add_field(name="Reason", value=reason[:1024], inline=False)
        await modlog.send(embed=embed,
                          allowed_mentions=discord.AllowedMentions(
                              users=True, roles=False, everyone=False))


@tree.command(name="warning", description="Warn a user for griefing behavior (Admin/Timeout Members only)")
@app_commands.describe(user="The user to warn", reason="Reason for the warning (optional)")
async def warning(interaction: discord.Interaction, user: discord.Member, reason: Optional[str] = None):
    # Check if user has admin or timeout members permission
    if not isinstance(interaction.user, discord.Member):
        return await interaction.response.send_message(
            "❌ This command can only be used in a server.", ephemeral=True
        )
    
    has_permission = (
        interaction.user.guild_permissions.administrator or 
        interaction.user.guild_permissions.moderate_members
    )
    
    if not has_permission:
        return await interaction.response.send_message(
            "❌ You need Administrator or Timeout Members permission to use this command.",
            ephemeral=True
        )
    
    # Add the warning
    await add_warning(user.id, interaction.user.id, reason)
    warning_count = await get_warning_count(user.id)
    
    # Send response
    reason_text = f"\n**Reason:** {reason}" if reason else ""
    await interaction.response.send_message(
        f"⚠️ {user.mention} has been warned by {interaction.user.mention}.{reason_text}\n"
        f"**Total Warnings:** {warning_count}\n"
        f"{'⛔ **User is now banned from creating tickets for 3 days!**' if warning_count >= 3 else ''}",
        ephemeral=False
    )


@tree.command(name="warninglist", description="List all warned users and their warning counts")
async def warninglist(interaction: discord.Interaction):
    warnings_data = await get_all_warnings()
    
    if not warnings_data:
        return await interaction.response.send_message(
            "No warnings have been issued yet.", ephemeral=True
        )
    
    embed = discord.Embed(
        title="⚠️ Warning List",
        description="Users who have been warned for griefing behavior",
        color=discord.Color.orange()
    )
    
    for user_id, warning_count, last_warned in warnings_data[:25]:  # Limit to 25 users
        user_mention = f"<@{user_id}>"
        from datetime import datetime
        last_warned_dt = datetime.fromisoformat(last_warned)
        last_warned_str = last_warned_dt.strftime("%Y-%m-%d %H:%M")
        
        status = "🚫 Banned from tickets" if warning_count >= 3 else "⚠️"
        embed.add_field(
            name=f"{status} {user_mention}",
            value=f"Warnings: **{warning_count}**\nLast warned: {last_warned_str}",
            inline=True
        )
    
    await interaction.response.send_message(embed=embed)


@tree.command(
    name="close_my_open_ticket",
    description="If your ticket channel was deleted, free your slot.")
async def close_my_open_ticket(interaction: discord.Interaction):
    async with aiosqlite.connect(DB_FILE) as db:
        async with db.execute(
                "SELECT channel_id FROM tickets WHERE guild_id=? AND requester_id=? AND status='open' LIMIT 1",
            (interaction.guild.id, interaction.user.id)) as cur:
            row = await cur.fetchone()
        if not row:
            return await interaction.response.send_message(
                "You have no open ticket.", ephemeral=True)
        await db.execute(
            "UPDATE tickets SET status='cancelled', closed_at=? WHERE guild_id=? AND requester_id=? AND status='open'",
            (datetime.utcnow().isoformat(), interaction.guild.id,
             interaction.user.id))
        await db.commit()
    await interaction.response.send_message(
        "Done. You can create a new ticket now.", ephemeral=True)


# ==================== EVENT HANDLERS ====================


@client.event
async def on_guild_channel_delete(channel: discord.abc.GuildChannel):
    if isinstance(channel, discord.TextChannel):
        async with aiosqlite.connect(DB_FILE) as db:
            await db.execute(
                "UPDATE tickets SET status='cancelled', closed_at=? WHERE channel_id=? AND status='open'",
                (datetime.utcnow().isoformat(), channel.id))
            await db.commit()


@client.event
async def on_ready():
    await init_db()

    client.add_view(VerificationView())
    client.add_view(ItemCategoryView())
    client.add_view(CreateTicketView())
    client.add_view(TicketActionsView())

    await tree.sync()

    print(f'✅ Bot is ready! Logged in as {client.user}')
    print(f'Bot is in {len(client.guilds)} server(s)')


# ==================== ERROR HANDLERS ====================


@setup_panel.error
async def setup_panel_error(interaction: discord.Interaction,
                            error: app_commands.AppCommandError):
    if isinstance(error, app_commands.errors.MissingPermissions):
        await interaction.response.send_message(
            "❌ You need Administrator permissions to use this command.",
            ephemeral=True)


@setup_ticket_panel.error
async def setup_panel_ticket_error(interaction: discord.Interaction, error):
    if isinstance(error, app_commands.errors.MissingPermissions):
        await interaction.response.send_message(
            "You need Manage Messages permission.", ephemeral=True)
    else:
        await interaction.response.send_message(f"Error: {error}",
                                                ephemeral=True)


@resetleaderboard.error
async def reset_error(interaction: discord.Interaction, error):
    if isinstance(error, app_commands.errors.MissingPermissions):
        await interaction.response.send_message(
            "You need Manage Messages permission.", ephemeral=True)
    else:
        await interaction.response.send_message(f"Error: {error}",
                                                ephemeral=True)


@set_points.error
async def set_points_error(interaction: discord.Interaction, error):
    if isinstance(error, app_commands.errors.MissingPermissions):
        await interaction.response.send_message(
            "You need Manage Messages permission.", ephemeral=True)
    else:
        await interaction.response.send_message(f"Error: {error}",
                                                ephemeral=True)


@pointsremove.error
async def pointsremove_error(interaction: discord.Interaction, error):
    if isinstance(error, app_commands.errors.MissingPermissions):
        await interaction.response.send_message(
            "You need Manage Messages permission.", ephemeral=True)
    else:
        await interaction.response.send_message(f"Error: {error}",
                                                ephemeral=True)


# ==================== RUN BOT ====================

if __name__ == "__main__":
    token = os.getenv('DISCORD_TOKEN')

    if not token:
        print("❌ ERROR: DISCORD_TOKEN environment variable is not set!")
        print("Please add your Discord bot token to the Secrets.")
        exit(1)

    client.run(token)
