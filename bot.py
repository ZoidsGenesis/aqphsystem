import discord
from discord import app_commands
from discord.ui import Button, View, Modal, TextInput
import aiohttp
from bs4 import BeautifulSoup
import sqlite3
import re
import os

# Initialize Discord bot with required intents
intents = discord.Intents.default()
intents.message_content = True
intents.members = True
client = discord.Client(intents=intents)
tree = app_commands.CommandTree(client)

# Guild to Role ID mapping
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

# Fallback role for users not in the mapped guilds
FALLBACK_ROLE_ID = 1427185190978981949

# Verified user role (given to all verified users)
VERIFIED_ROLE_ID = 1424952278296825980

# Log channel for verification confirmations
VERIFICATION_LOG_CHANNEL_ID = 1424962071165931622


# Helper function to normalize guild names for comparison
def normalize_guild_name(guild_name):
    """Normalize guild name: lowercase and remove extra spaces"""
    if not guild_name:
        return ""
    # Convert to lowercase and replace multiple spaces with single space
    return ' '.join(guild_name.lower().split())


# Database initialization
def init_db():
    conn = sqlite3.connect('bot.db')
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS verified_users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            aqw_username TEXT,
            guild_name TEXT,
            role_id INTEGER,
            verified_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    conn.commit()
    conn.close()


# Check if user is already verified
def is_user_verified(user_id):
    conn = sqlite3.connect('bot.db')
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM verified_users WHERE user_id = ?',
                   (user_id, ))
    result = cursor.fetchone()
    conn.close()
    return result is not None


# Store verified user in database
def store_verified_user(user_id, username, aqw_username, guild_name, role_id):
    conn = sqlite3.connect('bot.db')
    cursor = conn.cursor()
    cursor.execute(
        '''
        INSERT OR REPLACE INTO verified_users (user_id, username, aqw_username, guild_name, role_id)
        VALUES (?, ?, ?, ?, ?)
    ''', (user_id, username, aqw_username, guild_name, role_id))
    conn.commit()
    conn.close()


# Scrape AQW character page to get guild information
async def get_guild_from_aqw(username):
    url = f"https://account.aq.com/CharPage?id={username}"

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                    url, timeout=aiohttp.ClientTimeout(total=10)) as response:
                if response.status == 200:
                    html = await response.text()

                    # Check if character not found
                    if "Not Found!" in html or "Character not found" in html:
                        return None

                    # Look for guild= pattern in the page source (captures full multi-word guild names)
                    guild_match = re.search(r'guild=([^&"\']+)', html)
                    if guild_match:
                        guild_name = guild_match.group(1)
                        # URL decode if needed
                        guild_name = guild_name.replace('%20', ' ')
                        # Strip any trailing whitespace
                        guild_name = guild_name.strip()
                        return guild_name

                    return "No Guild"
                else:
                    return None
    except Exception as e:
        print(f"Error scraping AQW page: {e}")
        return None


# Modal for AQW username input
class VerificationModal(Modal, title="AQW Verification"):
    aqw_username = TextInput(label="AQW Username",
                             placeholder="Enter your AQW character name...",
                             required=True,
                             max_length=50)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        username = self.aqw_username.value.strip()

        # Check if user is admin (admins can verify unlimited times)
        is_admin = False
        if isinstance(interaction.user, discord.Member):
            is_admin = interaction.user.guild_permissions.administrator

        # Check if already verified (skip for admins)
        if not is_admin and is_user_verified(interaction.user.id):
            await interaction.followup.send("You have already been verified!",
                                            ephemeral=True)
            return

        # Scrape AQW character page
        guild_name = await get_guild_from_aqw(username)

        if guild_name is None:
            await interaction.followup.send(
                "Couldn't find character, please verify again and put your real username.",
                ephemeral=True)
            return

        # Normalize the scraped guild name for matching
        normalized_scraped_guild = normalize_guild_name(guild_name)

        # Find matching guild role (case-insensitive, space-normalized)
        role_id = FALLBACK_ROLE_ID
        matched_guild_key = None

        for guild_key, guild_role_id in GUILD_ROLES.items():
            if normalize_guild_name(guild_key) == normalized_scraped_guild:
                role_id = guild_role_id
                matched_guild_key = guild_key
                break

        # Assign the role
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

            # Get guild role
            guild_role = interaction.guild.get_role(role_id)

            # Get verified role (given to all verified users)
            verified_role = interaction.guild.get_role(VERIFIED_ROLE_ID)

            # Collect roles to assign
            roles_to_add = []
            if guild_role:
                roles_to_add.append(guild_role)
            if verified_role:
                roles_to_add.append(verified_role)

            # Assign all roles at once
            if roles_to_add:
                await interaction.user.add_roles(*roles_to_add)

                # Store in database
                store_verified_user(interaction.user.id, str(interaction.user),
                                    username, guild_name, role_id)

                # Change user's nickname to AQW username
                try:
                    await interaction.user.edit(nick=username)
                except discord.Forbidden:
                    print(
                        f"Cannot change nickname for {interaction.user} - insufficient permissions"
                    )
                except Exception as e:
                    print(f"Error changing nickname: {e}")

                # Send verification log to log channel
                try:
                    log_channel = interaction.guild.get_channel(
                        VERIFICATION_LOG_CHANNEL_ID)
                    if log_channel and hasattr(log_channel, 'send'):
                        # Create logo file attachment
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

                        # Build role added text with both guild role and verified role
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


# View with Verify button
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


# Slash command to setup verification panel
@tree.command(name="setup-panel-verification",
              description="Setup the verification panel (Admin only)")
@app_commands.checks.has_permissions(administrator=True)
async def setup_panel(interaction: discord.Interaction):
    # Create file objects for attachments
    welcome_gif = discord.File("assets/welcome.gif", filename="welcome.gif")

    # First embed - displays the GIF only
    gif_embed = discord.Embed(color=discord.Color.gold())
    gif_embed.set_image(url="attachment://welcome.gif")

    # Second embed - displays the welcome message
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

    # Create the view with the Verify button
    view = VerificationView()

    # Send both embeds with the button
    if interaction.channel and hasattr(interaction.channel, 'send'):
        await interaction.channel.send(file=welcome_gif,
                                       embeds=[gif_embed, welcome_embed],
                                       view=view)
        await interaction.response.send_message(
            "✅ Verification panel created!", ephemeral=True)
    else:
        await interaction.response.send_message(
            "❌ Cannot send messages in this channel.", ephemeral=True)


# Error handler for permission issues
@setup_panel.error
async def setup_panel_error(interaction: discord.Interaction,
                            error: app_commands.AppCommandError):
    if isinstance(error, app_commands.errors.MissingPermissions):
        await interaction.response.send_message(
            "❌ You need Administrator permissions to use this command.",
            ephemeral=True)


# Bot ready event
@client.event
async def on_ready():
    # Initialize database
    init_db()

    # Register persistent views so buttons work after bot restarts
    client.add_view(VerificationView())

    # Sync commands
    await tree.sync()

    print(f'✅ Bot is ready! Logged in as {client.user}')
    print(f'Bot is in {len(client.guilds)} server(s)')


# Run the bot
if __name__ == "__main__":
    # Get Discord token from environment variable
    token = os.getenv('DISCORD_TOKEN')

    if not token:
        print("❌ ERROR: DISCORD_TOKEN environment variable is not set!")
        print("Please add your Discord bot token to the Secrets.")
        exit(1)

    client.run(token)
