# bot.py
# ======================================================
# Discord Ticketing Bot (Xyborg)
# - Panel button → purpose select → details modal
# - Ad-hoc ticket channels (Helper role + requester + bot)
# - Single @Helper ping on ticket open
# - Cancel (requester/mods) / Complete (mods) with points
# - "Complete Ticket" lets mods pick ANY users (no role check); requester is excluded
# - Leaderboard, my stats, monthly stats, reset, set_points, pointsadd
# - Multi-line Rooms input (Shift+Enter); long room lists logged safely
# ======================================================

import os
import re
import io
import json
import asyncio
from pathlib import Path
from enum import Enum
from datetime import datetime, date
from typing import List, Dict, Optional
import aiosqlite
import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

# ---------- Config ----------
POINTS_FILE = "points.json"  # editable rewards per purpose
DB_FILE = "bot.db"  # SQLite db (auto-created)
HELPER_ROLE_NAME = "Helper"  # people with this role can see ticket channels
MODLOG_NAME = "cruel-helper-logs"  # will be created if missing

PURPOSES = [
    "Ultra Speaker",
    "Ultra Weeklies",
    "Ultra Dailies",
    "Temple Shrine",
    "Grim Challenge",
    "Spamming",
]

# Cooldown tracker for ticket completion (channel_id -> (user_id, timestamp))
completion_cooldowns: Dict[int, tuple] = {}


class PurposeName(str, Enum):
    ultra_speaker = "Ultra Speaker"
    ultra_weeklies = "Ultra Weeklies"
    ultra_dailies = "Ultra Dailies"
    temple_shrine = "Temple Shrine"
    grim_challenge = "Grim Challenge"
    spamming = "Spamming"


# ---------- Secrets ----------
# Try to load from .env file (for local development)
# On Sparkhost/production, env vars should be set directly
ENV_PATH = Path(__file__).with_name(".env")
if ENV_PATH.exists():
    load_dotenv(ENV_PATH)

TOKEN = os.getenv("DISCORD_TOKEN")
if not TOKEN:
    raise SystemExit(
        "DISCORD_TOKEN not set. Please set it as an environment variable.")

# ---------- Intents ----------
# Server Members intent helps with pickers and member lookups.
intents = discord.Intents.default()
intents.members = True

# Global default allowed mentions (safe: pings users only, not roles)
ALLOWED_MENTIONS = discord.AllowedMentions(everyone=False,
                                           users=True,
                                           roles=False,
                                           replied_user=False)

bot = commands.Bot(command_prefix="!",
                   intents=intents,
                   allowed_mentions=ALLOWED_MENTIONS)


# ---------- Points JSON helpers ----------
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


# ---------- DB ----------
async def init_db():
    async with aiosqlite.connect(DB_FILE) as db:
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

        # Migration: Add category_id column if it doesn't exist (backward compatible)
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


def slugify(text: str) -> str:
    import re as _re
    text = text.lower()
    text = _re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text[:80] if text else "ticket"


def get_helper_role(guild: discord.Guild) -> Optional[discord.Role]:
    return discord.utils.get(guild.roles, name=HELPER_ROLE_NAME)


async def get_or_create_modlog(
        guild: discord.Guild) -> Optional[discord.TextChannel]:
    for ch in guild.text_channels:
        if ch.name == MODLOG_NAME:
            return ch
    try:
        return await guild.create_text_channel(MODLOG_NAME)
    except discord.Forbidden:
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
            """
            INSERT INTO helper_points (user_id, points) VALUES (?, ?)
            ON CONFLICT(user_id) DO UPDATE SET points = points + excluded.points
        """, (user_id, points))
        await db.commit()


async def insert_ticket_helpers(ticket_id: int, helpers: List[int],
                                points_each: int):
    async with aiosqlite.connect(DB_FILE) as db:
        for h in set(helpers):
            await db.execute(
                "INSERT OR REPLACE INTO ticket_helpers (ticket_id, helper_id, points_awarded) VALUES (?,?,?)",
                (ticket_id, h, points_each))
        await db.commit()


# If a ticket channel is deleted manually, auto-cancel in DB
@bot.event
async def on_guild_channel_delete(channel: discord.abc.GuildChannel):
    if isinstance(channel, discord.TextChannel):
        async with aiosqlite.connect(DB_FILE) as db:
            await db.execute(
                "UPDATE tickets SET status='cancelled', closed_at=? WHERE channel_id=? AND status='open'",
                (datetime.utcnow().isoformat(), channel.id))
            await db.commit()


# Improved “one open ticket” check that auto-heals missing channels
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
        ch = bot.get_channel(channel_id)
        if ch is None:
            ch = await bot.fetch_channel(channel_id)
    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
        await close_ticket(channel_id, "cancelled")
        return False

    return True


# ---------- UI: Create Ticket panel ----------
class CreateTicketView(discord.ui.View):

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Create Ticket",
        style=discord.ButtonStyle.primary,
        custom_id="create_ticket_btn",
    )
    async def create_ticket_button(self, interaction: discord.Interaction,
                                   button: discord.ui.Button):
        if await user_has_open_ticket(interaction.guild.id,
                                      interaction.user.id):
            return await interaction.response.send_message(
                "You already have an open ticket. Please close it before creating another.",
                ephemeral=True)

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


# ---------- Modal: ticket details ----------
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
            label="Rooms",  # <=45 chars (Discord limit)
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

        bot_member = guild.get_member(interaction.client.user.id)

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
                mention_everyone=
                True  # allow the bot to mention roles in this channel
            )

        # Create a new category for this ticket
        category_name = f"Tickets - {self.purpose}"
        position = None

        # Get the position of the reference category (News category)
        reference_category_id = 1350991522513944789
        try:
            reference_category = guild.get_channel(reference_category_id)
            if reference_category is None:
                reference_category = await guild.fetch_channel(
                    reference_category_id)
            if reference_category and isinstance(reference_category,
                                                 discord.CategoryChannel):
                position = reference_category.position
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            pass

        category = None
        try:
            # Create the new category with the same permissions as the channel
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
            # Create the channel within the new category (inherits permissions automatically)
            channel = await guild.create_text_channel(chan_name,
                                                      category=category,
                                                      reason="Ticket created")
        except discord.Forbidden:
            # Clean up the category if channel creation fails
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


# ---------- Ticket actions (buttons) ----------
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
        is_mod = interaction.user.guild_permissions.manage_messages
        if not (is_requester or is_mod):
            return await interaction.followup.send(
                "Only the requester or mods can cancel.", ephemeral=True)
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
            is_mod = interaction.user.guild_permissions.manage_messages

            # If requester clicks, just mark as complete and notify mods
            if is_requester and not is_mod:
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

            # Only mods can proceed with actual completion
            if not is_mod:
                return await interaction.response.send_message(
                    "Only mods can complete tickets.", ephemeral=True)

            channel_id = interaction.channel.id
            now = datetime.utcnow().timestamp()

            # Check if there's an active cooldown
            if channel_id in completion_cooldowns:
                other_user_id, cooldown_time = completion_cooldowns[channel_id]
                if now - cooldown_time < 60:
                    time_left = int(60 - (now - cooldown_time))
                    other_user = f"<@{other_user_id}>"
                    return await interaction.response.send_message(
                        f"{other_user} is already completing this ticket. Please wait {time_left} seconds.",
                        ephemeral=True)

            # Set cooldown and notify channel
            completion_cooldowns[channel_id] = (interaction.user.id, now)

            await interaction.response.defer(ephemeral=True)

            try:
                await interaction.channel.send(
                    f"🔄 {interaction.user.mention} has initiated ticket completion. Finalizing selection...",
                    allowed_mentions=discord.AllowedMentions(users=True,
                                                             roles=False,
                                                             everyone=False))
            except:
                pass

            view = CompleteAwardUserPickerView(ticket, channel_id)
            await interaction.followup.send(
                content=
                "Pick helper(s) (type to search). Anyone can be selected. Requester cannot be credited.\n**You have 1 minute to finalize.**",
                view=view,
                ephemeral=True)

            # Start timeout task
            asyncio.create_task(
                self._completion_timeout(channel_id, interaction.user.id, now))

        except Exception as e:
            import traceback
            traceback.print_exc()
            if interaction.response.is_done():
                await interaction.followup.send(f"Error opening picker: `{e}`",
                                                ephemeral=True)
            else:
                await interaction.response.send_message(
                    f"Error opening picker: `{e}`", ephemeral=True)

    async def _completion_timeout(self, channel_id: int, user_id: int,
                                  start_time: float):
        await asyncio.sleep(60)
        if channel_id in completion_cooldowns:
            saved_user_id, saved_time = completion_cooldowns[channel_id]
            if saved_user_id == user_id and saved_time == start_time:
                del completion_cooldowns[channel_id]
                try:
                    channel = bot.get_channel(channel_id)
                    if channel:
                        await channel.send(
                            f"⏱️ Completion timeout: <@{user_id}> did not finalize the ticket. The completion process has been reset.",
                            allowed_mentions=discord.AllowedMentions(
                                users=True, roles=False, everyone=False))
                except:
                    pass


# ---------- Searchable user picker (no role gate; requester excluded) ----------
class HelperUserSelect(discord.ui.UserSelect):

    def __init__(self):
        super().__init__(placeholder="Pick helpers… (type to search)",
                         min_values=1,
                         max_values=25)

    async def callback(self, interaction: discord.Interaction):
        self.view.selected_ids = [u.id for u in self.values]
        await interaction.response.defer(ephemeral=True)


class CompleteAwardUserPickerView(discord.ui.View):

    def __init__(self, ticket: dict, channel_id: int = None):
        super().__init__(timeout=180)
        self.ticket = ticket
        self.channel_id = channel_id
        self.selected_ids: List[int] = []
        self.add_item(HelperUserSelect())

    @discord.ui.button(label="Confirm & Close",
                       style=discord.ButtonStyle.success)
    async def confirm(self, interaction: discord.Interaction,
                      button: discord.ui.Button):
        if not interaction.user.guild_permissions.manage_messages:
            return await interaction.response.send_message(
                "Only mods can confirm.", ephemeral=True)

        # respond once, then followups
        await interaction.response.defer(ephemeral=True)

        if not self.selected_ids:
            return await interaction.followup.send(
                "Select at least one helper.", ephemeral=True)

        selected = set(self.selected_ids)
        if self.ticket["requester_id"] in selected:
            selected.remove(self.ticket["requester_id"])
            await interaction.followup.send(
                "Requester cannot be credited and was removed from the selection.",
                ephemeral=True)
        if not selected:
            return await interaction.followup.send(
                "No valid helpers left to award.", ephemeral=True)

        try:
            # Clear the cooldown since completion is being finalized
            if self.channel_id and self.channel_id in completion_cooldowns:
                del completion_cooldowns[self.channel_id]

            points_each = POINTS.get(self.ticket["purpose"], 1)

            for uid in selected:
                await add_points(uid, points_each)
            await insert_ticket_helpers(self.ticket["ticket_id"],
                                        list(selected), points_each)

            # Send confirmation message before channel deletion
            await interaction.followup.send("Awarded and closed. ✅",
                                            ephemeral=True)

            try:
                mentions = " ".join(f"<@{uid}>" for uid in selected)
                await interaction.channel.send(
                    f"Thanks {mentions}! +{points_each} point(s) each. Closing in 2s…",
                    allowed_mentions=discord.AllowedMentions(users=True,
                                                             roles=False,
                                                             everyone=False))
                await asyncio.sleep(2)
            except Exception:
                pass

            await close_ticket(interaction.channel.id, "completed")
            updated_ticket = await get_ticket_by_channel(interaction.channel.id
                                                         )
            await log_and_delete(interaction.channel,
                                 updated_ticket,
                                 completed=True,
                                 helpers=list(selected),
                                 points_each=points_each,
                                 moderator=interaction.user)

        except Exception as e:
            import traceback
            traceback.print_exc()
            await interaction.followup.send(f"Error closing ticket: `{e}`",
                                            ephemeral=True)


# ---------- Logging & delete ----------
async def log_and_delete(channel: discord.TextChannel,
                         ticket: dict,
                         completed: bool,
                         helpers: List[int],
                         points_each: int = 0,
                         moderator: Optional[discord.Member] = None,
                         cancelled_by: Optional[discord.Member] = None):
    guild = channel.guild
    modlog = await get_or_create_modlog(guild)

    title = f"Ticket {'Completed' if completed else 'Cancelled'} — {ticket['purpose']}"
    embed = discord.Embed(
        title=title,
        color=discord.Color.green() if completed else discord.Color.red())

    # --- New and improved checks for timestamps ---
    opened_dt = None
    if 'opened_at' in ticket and ticket['opened_at']:
        opened_dt = datetime.fromisoformat(ticket['opened_at'])

    completion_time_str = ""
    moderator_mention = "(N/A)"
    if completed and opened_dt and 'closed_at' in ticket and ticket[
            'closed_at']:
        closed_dt = datetime.fromisoformat(ticket['closed_at'])
        duration = closed_dt - opened_dt
        seconds = duration.total_seconds()
        hours, remainder = divmod(seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        completion_time_str = f"{int(hours)}h {int(minutes)}m {int(seconds)}s"
        if moderator:
            moderator_mention = moderator.mention

    embed.add_field(
        name="Requester",
        value=f"<@{ticket['requester_id']}> ({ticket['requester_name']})",
        inline=False)

    # Use inline=True for the following fields to save space
    embed.add_field(name="IGN / Server",
                    value=f"`{ticket['ign']}` / `{ticket['server']}`",
                    inline=True)

    if opened_dt:
        embed.add_field(name="Opened At",
                        value=f"<t:{int(opened_dt.timestamp())}:f>",
                        inline=True)
    else:
        embed.add_field(name="Opened At", value="N/A", inline=True)

    embed.add_field(name="Channel", value=f"#{channel.name}", inline=True)

    # Add description if it exists
    description_text = ticket.get("description", "") or ""
    if description_text:
        if len(description_text) <= 1024:
            embed.add_field(name="Description",
                            value=description_text,
                            inline=False)
        else:
            embed.add_field(name="Description",
                            value=description_text[:1020] + "...",
                            inline=False)

    # Add fields for completed/cancelled tickets
    if completed:
        embed.add_field(name="Completed by",
                        value=moderator_mention,
                        inline=False)
        embed.add_field(name="Completion Time",
                        value=completion_time_str,
                        inline=False)
    elif cancelled_by:
        embed.add_field(name="Cancelled by",
                        value=cancelled_by.mention,
                        inline=False)

    # Rooms may be long (multi-line). Use preview + file if too long for an embed field.
    rooms_raw = ticket.get("room", "") or ""
    rooms_file = None
    rooms_block = f"```\n{rooms_raw}\n```"
    if len(rooms_block) <= 1024:
        embed.add_field(name="Rooms", value=rooms_block, inline=False)
    else:
        preview = rooms_raw[:900] + "\n… (truncated, full list attached)"
        embed.add_field(name="Rooms (preview)",
                        value=f"```\n{preview}\n```",
                        inline=False)
        rooms_file = discord.File(io.BytesIO(
            rooms_raw.encode("utf-8", errors="replace")),
                                  filename=f"rooms_{channel.id}.txt")

    if completed:
        if helpers:
            embed.add_field(name="Helpers Awarded",
                            value="\n".join(f"<@{h}> +{points_each}"
                                            for h in helpers),
                            inline=False)
        else:
            embed.add_field(name="Helpers Awarded",
                            value="(none)",
                            inline=False)

    if modlog:
        try:
            if rooms_file:
                await modlog.send(embed=embed,
                                  file=rooms_file,
                                  allowed_mentions=discord.AllowedMentions(
                                      users=True, roles=False, everyone=False))
            else:
                await modlog.send(embed=embed,
                                  allowed_mentions=discord.AllowedMentions(
                                      users=True, roles=False, everyone=False))
        except (discord.Forbidden, discord.HTTPException):
            summary = (
                f"{title}\n"
                f"Requester: <@{ticket['requester_id']}> ({ticket['requester_name']})\n"
                f"IGN/Server: {ticket['ign']} / {ticket['server']}\n"
                f"Description: {description_text if description_text else '(none)'}\n"
                f"Opened: {ticket['opened_at']}\n"
                f"Channel: #{channel.name}\n")
            if completed and helpers:
                summary += "Helpers: " + ", ".join(f"<@{h}> (+{points_each})"
                                                   for h in helpers)
            if rooms_file:
                try:
                    await modlog.send(summary,
                                      file=rooms_file,
                                      allowed_mentions=discord.AllowedMentions(
                                          users=True,
                                          roles=False,
                                          everyone=False))
                except Exception:
                    pass
            else:
                rooms_safe = rooms_raw if len(
                    rooms_raw) <= 1500 else rooms_raw[:1500] + "…"
                try:
                    await modlog.send(summary + f"\nRooms:\n{rooms_safe}",
                                      allowed_mentions=discord.AllowedMentions(
                                          users=True,
                                          roles=False,
                                          everyone=False))
                except Exception:
                    pass

        # Generate and send transcript file with actual messages
        try:
            transcript_lines = [
                f"=== TICKET TRANSCRIPT ===",
                f"Status: {'COMPLETED' if completed else 'CANCELLED'}",
                f"Purpose: {ticket['purpose']}",
                f"Channel: #{channel.name}",
                f"",
                f"--- Requester Information ---",
                f"User: {ticket['requester_name']} (ID: {ticket['requester_id']})",
                f"IGN: {ticket['ign']}",
                f"Server: {ticket['server']}",
                f"",
                f"--- Description ---",
                f"{description_text if description_text else '(No description provided)'}",
                f"",
                f"--- Rooms ---",
                f"{rooms_raw}",
                f"",
                f"--- Timeline ---",
            ]

            if opened_dt:
                transcript_lines.append(
                    f"Opened At: {opened_dt.strftime('%Y-%m-%d %H:%M:%S UTC')}"
                )

            if completed and 'closed_at' in ticket and ticket['closed_at']:
                closed_dt = datetime.fromisoformat(ticket['closed_at'])
                transcript_lines.append(
                    f"Closed At: {closed_dt.strftime('%Y-%m-%d %H:%M:%S UTC')}"
                )
                transcript_lines.append(f"Duration: {completion_time_str}")

            if completed:
                transcript_lines.append("")
                transcript_lines.append("--- Completion Details ---")
                if moderator:
                    transcript_lines.append(
                        f"Completed By: {moderator.name} (ID: {moderator.id})")
                if helpers:
                    transcript_lines.append(
                        f"Helpers Awarded ({points_each} points each):")
                    for h in helpers:
                        transcript_lines.append(f"  - User ID: {h}")
                else:
                    transcript_lines.append("No helpers were awarded points.")

            # Fetch and include channel messages
            transcript_lines.append("")
            transcript_lines.append("--- Channel Messages ---")
            try:
                messages = []
                async for message in channel.history(limit=500,
                                                     oldest_first=True):
                    messages.append(message)

                if messages:
                    for msg in messages:
                        timestamp = msg.created_at.strftime(
                            '%Y-%m-%d %H:%M:%S UTC')
                        author = f"{msg.author.name} (ID: {msg.author.id})"
                        content = msg.content if msg.content else "[No text content]"

                        transcript_lines.append(f"[{timestamp}] {author}:")
                        transcript_lines.append(f"  {content}")

                        if msg.attachments:
                            for att in msg.attachments:
                                transcript_lines.append(
                                    f"  [Attachment: {att.filename} - {att.url}]"
                                )

                        if msg.embeds:
                            transcript_lines.append(
                                f"  [Message contains {len(msg.embeds)} embed(s)]"
                            )

                        transcript_lines.append("")
                else:
                    transcript_lines.append("No messages found in channel.")
            except Exception as e:
                transcript_lines.append(f"Error fetching messages: {e}")

            transcript_lines.append("")
            transcript_lines.append("=== END OF TRANSCRIPT ===")

            transcript_content = "\n".join(transcript_lines)
            transcript_file = discord.File(
                io.BytesIO(transcript_content.encode("utf-8",
                                                     errors="replace")),
                filename=f"transcript_{channel.id}_{ticket['ticket_id']}.txt")

            await modlog.send(
                content=f"📄 Transcript for ticket #{channel.name}",
                file=transcript_file,
                allowed_mentions=discord.AllowedMentions(users=False,
                                                         roles=False,
                                                         everyone=False))
        except Exception as e:
            print(f"Failed to send transcript: {e}")
    # Delete the channel
    try:
        await channel.delete(reason="Ticket closed")
    except discord.Forbidden:
        overwrites = channel.overwrites
        overwrites[channel.guild.default_role] = discord.PermissionOverwrite(
            view_channel=False, send_messages=False)
        await channel.edit(overwrites=overwrites,
                           reason="Closing ticket (no delete perms)")

    # Delete the category if it exists
    category_id = ticket.get('category_id')
    if category_id:
        try:
            category = guild.get_channel(category_id)
            if category is None:
                category = await guild.fetch_channel(category_id)
            if category and isinstance(category, discord.CategoryChannel):
                # Delete the category (only if it's empty)
                await category.delete(reason="Ticket category cleanup")
        except (discord.NotFound, discord.Forbidden,
                discord.HTTPException) as e:
            print(f"Failed to delete category {category_id}: {e}")


# ---------- Slash commands ----------
@bot.tree.command(name="setup_ticket_panel",
                  description="Post the Create Ticket panel here (mods only).")
@app_commands.checks.has_permissions(manage_messages=True)
async def setup_ticket_panel(interaction: discord.Interaction):
    embed = discord.Embed(
        title="Need Help? Create a Ticket",
        description=
        ("Click **Create Ticket** to start.\n"
         "You'll choose a purpose, then enter your IGN / Server / Room.\n"
         f"Ticket channels are visible to the `{HELPER_ROLE_NAME}` role and your account."
         ),
        color=0x520a05)
    embed.set_thumbnail(url="https://i.imgur.com/9i0XBte.png")

    await interaction.channel.send(embed=embed, view=CreateTicketView())
    await interaction.response.send_message(
        "Ticket panel created successfully!", ephemeral=True)


@bot.tree.command(
    name="leaderboard",
    description="Show top 20 helpers and top 5 requesters by points.")
async def leaderboard(interaction: discord.Interaction):
    async with aiosqlite.connect(DB_FILE) as db:
        # Top 20 helpers
        async with db.execute(
                "SELECT user_id, points FROM helper_points WHERE points > 0 ORDER BY points DESC LIMIT 20"
        ) as cur:
            helper_rows = await cur.fetchall()

        # Top 5 requesters by ticket count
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

    # Helpers section
    if helper_rows:
        lines = [
            f"**#{i}** <@{uid}> — **{pts}** pts"
            for i, (uid, pts) in enumerate(helper_rows, start=1)
        ]
        embed.add_field(name="🏆 Top 20 Helpers",
                        value="\n".join(lines),
                        inline=False)

    # Requesters section
    if requester_rows:
        lines = [
            f"**#{i}** <@{uid}> — **{count}** ticket{'s' if count != 1 else ''}"
            for i, (uid, count) in enumerate(requester_rows, start=1)
        ]
        embed.add_field(name="📋 Top 5 Requesters",
                        value="\n".join(lines),
                        inline=False)

    await interaction.response.send_message(embed=embed)


@bot.tree.command(
    name="mystats",
    description="See your detailed helper and requester profile.")
async def mystats(interaction: discord.Interaction):
    uid = interaction.user.id

    async with aiosqlite.connect(DB_FILE) as db:
        # Points
        async with db.execute(
                "SELECT points FROM helper_points WHERE user_id=?",
            (uid, )) as cur:
            row = await cur.fetchone()
        pts = int(row[0]) if row else 0

        # Rank
        async with db.execute(
            "SELECT COUNT(*) FROM helper_points WHERE points > ?",
            (pts, )) as cur:
            higher = (await cur.fetchone())[0]
        rank = higher + 1 if pts > 0 else None

        # Tickets helped (distinct) **completed only**
        async with db.execute(
            """
            SELECT COUNT(DISTINCT th.ticket_id)
            FROM ticket_helpers th
            JOIN tickets t ON t.ticket_id = th.ticket_id
            WHERE th.helper_id = ? AND t.status='completed'
        """, (uid, )) as cur:
            helped = int((await cur.fetchone())[0] or 0)

        # Tickets created (all statuses) - informational
        async with db.execute(
                "SELECT COUNT(*) FROM tickets WHERE requester_id=?",
            (uid, )) as cur:
            created = int((await cur.fetchone())[0] or 0)

        # Total **completed** tickets overall (for participation %)
        async with db.execute(
                "SELECT COUNT(*) FROM tickets WHERE status='completed'"
        ) as cur:
            total_tickets = int((await cur.fetchone())[0] or 0)

        # Per-purpose participation and points (**completed only**)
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

        # Per-purpose total **completed** tickets for participation rate
        async with db.execute(
                "SELECT purpose, COUNT(*) FROM tickets WHERE status='completed' GROUP BY purpose"
        ) as cur:
            totals = await cur.fetchall()
        total_by_purpose = {p: c for (p, c) in totals}

        # Requester stats by category (all statuses)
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

    # Build pretty embed
    user = interaction.user
    embed = discord.Embed(title="My Stats",
                          color=discord.Color.teal(),
                          timestamp=datetime.utcnow())
    embed.set_author(name=user.display_name,
                     icon_url=user.display_avatar.url
                     if user.display_avatar else discord.Embed.Empty)
    embed.set_thumbnail(url=user.display_avatar.url if user.
                        display_avatar else discord.Embed.Empty)

    # Top line numbers
    points_text = f"**Points Earned:** {pts} pts"
    rank_text = f"**Leaderboard Rank:** {'#'+str(rank) if rank else '—'}"

    embed.add_field(name="Stats",
                    value=f"{points_text}\n{rank_text}",
                    inline=False)

    # Best category (by joined)
    best_cat = None
    if purpose_rows:
        # purpose_rows entries are tuples (purpose, joined, pts)
        best_cat = max(purpose_rows, key=lambda r: (r[1], r[2]))[0]

    if best_cat:
        embed.add_field(name="Best Category",
                        value=f"{best_cat}",
                        inline=False)

    # Participation line (completed tickets only)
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

    # Per-purpose breakdown (points + participation rate)
    if purpose_rows:
        lines = []
        for purpose, joined, pts_p in purpose_rows:
            denom = total_by_purpose.get(purpose, 0) or 1
            pr = (joined / denom) * 100
            lines.append(
                f"• **{purpose}** — {pts_p} pts • {pr:.0f}% of {denom} tickets"
            )
        value = "\n".join(lines[:20])  # keep it compact
        embed.add_field(name="By Purpose (Helper)", value=value, inline=False)

    # Requester stats breakdown by category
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


@bot.tree.command(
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


@bot.tree.command(name="resetleaderboard",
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


@bot.tree.command(name="set_points",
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


# Manual credit
# REPLACE your existing /pointsadd with this version
@bot.tree.command(
    name="pointsadd",
    description="Manually add helper points for one ticket (mods only).")
@app_commands.describe(member="Who to credit",
                       purpose="Ticket type (purpose)",
                       reason="Optional note for the mod log")
@app_commands.checks.has_permissions(manage_messages=True)
async def pointsadd(
        interaction: discord.Interaction,
        member: discord.Member,
        purpose: PurposeName,  # dropdown of purposes
        reason: Optional[str] = None):
    # derive points from current config
    purpose_str = purpose.value
    points_each = POINTS.get(purpose_str, 1)

    # add points
    await add_points(member.id, points_each)

    # confirm to the moderator
    await interaction.response.send_message(
        f"Added **{points_each}** points to {member.mention} for **{purpose_str}**.",
        ephemeral=True)

    # log to mod-log
    modlog = await get_or_create_modlog(interaction.guild)
    if modlog:
        embed = discord.Embed(title="Manual Points Award",
                              color=discord.Color.orange())
        embed.add_field(name="Helper",
                        value=f"{member.mention} ({member.id})",
                        inline=False)
        embed.add_field(name="Awarded By",
                        value=interaction.user.mention,
                        inline=True)
        embed.add_field(name="Purpose", value=purpose_str, inline=True)
        embed.add_field(name="Amount", value=f"**{points_each}**", inline=True)
        if reason:
            embed.add_field(name="Reason", value=reason[:1024], inline=False)
        await modlog.send(embed=embed,
                          allowed_mentions=discord.AllowedMentions(
                              users=True, roles=False, everyone=False))


@bot.tree.command(name="pointsremove",
                  description="Manually remove helper points (mods only).")
@app_commands.describe(member="Who to deduct points from",
                       purpose="Ticket type (purpose)",
                       reason="Optional note for the mod log")
@app_commands.checks.has_permissions(manage_messages=True)
async def pointsremove(interaction: discord.Interaction,
                       member: discord.Member,
                       purpose: PurposeName,
                       reason: Optional[str] = None):
    purpose_str = purpose.value
    points_each = POINTS.get(purpose_str, 1)

    await add_points(member.id, -points_each)

    await interaction.response.send_message(
        f"Removed **{points_each}** points from {member.mention} for **{purpose_str}**.",
        ephemeral=True)

    modlog = await get_or_create_modlog(interaction.guild)
    if modlog:
        embed = discord.Embed(title="Manual Points Removal",
                              color=discord.Color.dark_red())
        embed.add_field(name="Helper",
                        value=f"{member.mention} ({member.id})",
                        inline=False)
        embed.add_field(name="Removed By",
                        value=interaction.user.mention,
                        inline=True)
        embed.add_field(name="Purpose", value=purpose_str, inline=True)
        embed.add_field(name="Amount",
                        value=f"**-{points_each}**",
                        inline=True)
        if reason:
            embed.add_field(name="Reason", value=reason[:1024], inline=False)
        await modlog.send(embed=embed,
                          allowed_mentions=discord.AllowedMentions(
                              users=True, roles=False, everyone=False))


# Escape hatch when a channel got deleted manually
@bot.tree.command(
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


# ---------- Lifecycle ----------
@bot.event
async def on_ready():
    await init_db()
    try:
        await bot.tree.sync()
    except Exception as e:
        print("Command sync error:", e)

    bot.add_view(CreateTicketView())
    bot.add_view(TicketActionsView())

    print(f"Logged in as {bot.user} (ID: {bot.user.id})")
    print("Ready.")


# ---------- Error helpers ----------
@setup_ticket_panel.error
async def setup_panel_error(interaction: discord.Interaction, error):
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


# ---------- Run ----------
if __name__ == "__main__":
    bot.run(TOKEN)
