package com.neuraldeck.chat.ui

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.material.icons.outlined.Lock
import androidx.compose.material.icons.outlined.LockOpen
import androidx.compose.material.icons.outlined.Star
import androidx.compose.material.icons.outlined.StarBorder
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.ButtonDefaults
import androidx.activity.compose.BackHandler
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.graphics.Color
import androidx.compose.foundation.background
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.AddComment
import androidx.compose.material.icons.outlined.Checklist
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.Cloud
import androidx.compose.material.icons.outlined.CloudOff
import androidx.compose.material.icons.outlined.Delete
import androidx.compose.material.icons.outlined.DeleteSweep
import androidx.compose.material.icons.outlined.Edit
import androidx.compose.material.icons.outlined.MoreVert
import androidx.compose.material.icons.outlined.PushPin
import androidx.compose.material.icons.outlined.Search
import androidx.compose.material.icons.outlined.SelectAll
import androidx.compose.material.icons.outlined.Settings
import androidx.compose.material.icons.outlined.Share
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Checkbox
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LocalTextStyle
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalDrawerSheet
import androidx.compose.material3.NavigationDrawerItem
import androidx.compose.material3.NavigationDrawerItemDefaults
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.neuraldeck.chat.data.db.ConversationEntity
import java.util.Calendar
import java.util.Date

/**
 * The chat list behind the menu button, laid out like the Gemini app's
 * drawer: a search pill on top, New chat, then the recent chats under
 * date headers, and Settings at the bottom. Each row has a ⋮ (long-press
 * works too) with Pin, Rename, Share and Delete; the ⋮ by the search pill
 * opens a selection mode for bulk pin/unpin and delete, and Delete all.
 */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun ConversationDrawer(
    conversations: List<ConversationEntity>, currentId: String?, connection: Connection,
    onNew: () -> Unit, onOpen: (String) -> Unit, onDelete: (String) -> Unit, onRename: (String, String) -> Unit,
    onPin: (String, Boolean) -> Unit, onShare: (String) -> Unit,
    onFavorite: (String, Boolean) -> Unit, onLock: (String, Boolean) -> Unit,
    onDeleteMany: (List<String>) -> Unit, onPinMany: (List<String>, Boolean) -> Unit, onDeleteAll: () -> Unit,
    onFavoriteMany: (List<String>, Boolean) -> Unit, onLockMany: (List<String>, Boolean) -> Unit,
    onRefresh: () -> Unit, onSettings: () -> Unit,
    /** Whether the drawer is on screen: selection mode ends when it closes. */
    open: Boolean = true,
    /** Chats are mirrored to the deck account, so a delete reaches there too. */
    onDeck: Boolean = false,
) {
    var query by rememberSaveable { mutableStateOf("") }
    var menuFor by remember { mutableStateOf<ConversationEntity?>(null) }
    var renaming by remember { mutableStateOf<ConversationEntity?>(null) }
    var deleting by remember { mutableStateOf<ConversationEntity?>(null) }
    var headerMenu by remember { mutableStateOf(false) }
    var selecting by remember { mutableStateOf(false) }
    var selected by remember { mutableStateOf(setOf<String>()) }
    var confirmMany by remember { mutableStateOf(false) }
    var confirmAll by remember { mutableStateOf(false) }
    val filtered = remember(conversations, query) {
        if (query.isBlank()) conversations else conversations.filter { it.title.contains(query, ignoreCase = true) }
    }
    // Selections of chats that no longer exist fall away on their own.
    val chosen = remember(selected, conversations) { conversations.filter { it.id in selected } }
    fun stopSelecting() { selecting = false; selected = emptySet() }
    LaunchedEffect(open) { if (!open) stopSelecting() }
    BackHandler(enabled = open && selecting) { stopSelecting() }
    val where = if (onDeck) "from this device and your deck account" else "from this device"
    val lockedCount = conversations.count { it.locked }
    fun lockedNote(n: Int) = if (n == 0) "" else " $n locked chat${if (n == 1) " stays" else "s stay"}."
    val itemColors = NavigationDrawerItemDefaults.colors(
        selectedContainerColor = MaterialTheme.colorScheme.surfaceContainerHighest,
        unselectedContainerColor = MaterialTheme.colorScheme.surfaceContainerLow,
    )

    ModalDrawerSheet(
        modifier = Modifier.fillMaxHeight(),
        drawerContainerColor = MaterialTheme.colorScheme.surfaceContainerLow,
        drawerShape = RoundedCornerShape(topEnd = 28.dp, bottomEnd = 28.dp),
    ) {
        Column(Modifier.fillMaxHeight().statusBarsPadding()) {
            Spacer(Modifier.height(12.dp))
            if (selecting) {
                Row(Modifier.fillMaxWidth().padding(start = 20.dp, end = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text("${chosen.size} selected", style = MaterialTheme.typography.titleMedium, modifier = Modifier.weight(1f))
                    val allChosen = filtered.isNotEmpty() && filtered.all { it.id in selected }
                    IconButton(onClick = { selected = if (allChosen) emptySet() else filtered.map { it.id }.toSet() }) {
                        Icon(Icons.Outlined.SelectAll, if (allChosen) "Select none" else "Select all")
                    }
                    val allPinned = chosen.isNotEmpty() && chosen.all { it.pinned }
                    IconButton(enabled = chosen.isNotEmpty(), onClick = { onPinMany(chosen.map { it.id }, !allPinned) }) {
                        Icon(Icons.Outlined.PushPin, if (allPinned) "Unpin selected" else "Pin selected")
                    }
                    val allFav = chosen.isNotEmpty() && chosen.all { it.favorite }
                    IconButton(enabled = chosen.isNotEmpty(), onClick = { onFavoriteMany(chosen.map { it.id }, !allFav) }) {
                        Icon(if (allFav) Icons.Outlined.Star else Icons.Outlined.StarBorder, if (allFav) "Unfavorite selected" else "Favorite selected")
                    }
                    val allLocked = chosen.isNotEmpty() && chosen.all { it.locked }
                    IconButton(enabled = chosen.isNotEmpty(), onClick = { onLockMany(chosen.map { it.id }, !allLocked) }) {
                        Icon(if (allLocked) Icons.Outlined.LockOpen else Icons.Outlined.Lock, if (allLocked) "Unlock selected" else "Lock selected")
                    }
                    IconButton(enabled = chosen.any { !it.locked }, onClick = { confirmMany = true }) { Icon(Icons.Outlined.Delete, "Delete selected") }
                    IconButton(onClick = { stopSelecting() }) { Icon(Icons.Outlined.Close, "Done") }
                }
                Text("Tap chats to select them.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(start = 20.dp, top = 2.dp))
            } else {
                Row(Modifier.fillMaxWidth().padding(start = 12.dp, end = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                    Row(
                        Modifier.weight(1f).height(48.dp).clip(CircleShape).background(MaterialTheme.colorScheme.surfaceContainerHigh).padding(horizontal = 16.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Icon(Icons.Outlined.Search, null, Modifier.size(22.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
                        Spacer(Modifier.width(12.dp))
                        Box(Modifier.weight(1f)) {
                            if (query.isEmpty()) Text("Search chats", color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.bodyLarge)
                            BasicTextField(
                                value = query, onValueChange = { query = it }, singleLine = true,
                                textStyle = LocalTextStyle.current.merge(MaterialTheme.typography.bodyLarge).copy(color = MaterialTheme.colorScheme.onSurface),
                                cursorBrush = SolidColor(MaterialTheme.colorScheme.primary),
                                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                                modifier = Modifier.fillMaxWidth(),
                            )
                        }
                        if (query.isNotEmpty()) IconButton(onClick = { query = "" }, modifier = Modifier.size(28.dp)) {
                            Icon(Icons.Outlined.Close, "Clear", Modifier.size(18.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                    }
                    Box {
                        IconButton(onClick = { headerMenu = true }) { Icon(Icons.Outlined.MoreVert, "Manage chats") }
                        DropdownMenu(expanded = headerMenu, onDismissRequest = { headerMenu = false }, shape = MaterialTheme.shapes.medium,
                            containerColor = MaterialTheme.colorScheme.surfaceContainerHigh) {
                            DropdownMenuItem(text = { Text("Select chats") }, leadingIcon = { Icon(Icons.Outlined.Checklist, null) },
                                enabled = conversations.isNotEmpty(), onClick = { headerMenu = false; selecting = true })
                            DropdownMenuItem(text = { Text("Delete all chats") }, leadingIcon = { Icon(Icons.Outlined.DeleteSweep, null) },
                                enabled = conversations.size > lockedCount, onClick = { headerMenu = false; confirmAll = true })
                        }
                    }
                }
            }
            Spacer(Modifier.height(12.dp))
            if (!selecting) {
                NavigationDrawerItem(
                    label = { Text("New chat") }, icon = { Icon(Icons.Outlined.AddComment, null) },
                    selected = false, onClick = onNew, colors = itemColors,
                    modifier = Modifier.padding(NavigationDrawerItemDefaults.ItemPadding),
                )
            }
            LazyColumn(Modifier.weight(1f)) {
                var lastGroup = ""
                for (c in filtered) {
                    val g = groupLabel(c)
                    if (g != lastGroup) {
                        lastGroup = g
                        item(key = "g-$g") {
                            Text(g, style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.onSurfaceVariant,
                                modifier = Modifier.padding(start = 28.dp, top = 18.dp, bottom = 6.dp))
                        }
                    }
                    item(key = c.id) {
                        if (selecting) {
                            val checked = c.id in selected
                            NavigationDrawerItem(
                                label = { Text(c.title, maxLines = 1, overflow = TextOverflow.Ellipsis) },
                                icon = { Checkbox(checked = checked, onCheckedChange = null) },
                                selected = checked, colors = itemColors,
                                onClick = { selected = if (checked) selected - c.id else selected + c.id },
                                modifier = Modifier.padding(NavigationDrawerItemDefaults.ItemPadding),
                            )
                        } else {
                            Row(Modifier.padding(NavigationDrawerItemDefaults.ItemPadding), verticalAlignment = Alignment.CenterVertically) {
                                ChatRow(c.title, pinned = c.pinned, favorite = c.favorite, locked = c.locked, selected = c.id == currentId,
                                    modifier = Modifier.weight(1f), onClick = { onOpen(c.id) }, onLongClick = { menuFor = c })
                                Box {
                                    IconButton(onClick = { menuFor = c }, modifier = Modifier.size(40.dp)) {
                                        Icon(Icons.Outlined.MoreVert, "Chat options", Modifier.size(20.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
                                    }
                                    DropdownMenu(expanded = menuFor?.id == c.id, onDismissRequest = { menuFor = null }, shape = MaterialTheme.shapes.medium,
                                        containerColor = MaterialTheme.colorScheme.surfaceContainerHigh) {
                                        DropdownMenuItem(text = { Text(if (c.favorite) "Unfavorite" else "Favorite") },
                                            leadingIcon = { Icon(if (c.favorite) Icons.Outlined.Star else Icons.Outlined.StarBorder, null) },
                                            onClick = { menuFor = null; onFavorite(c.id, !c.favorite) })
                                        DropdownMenuItem(text = { Text(if (c.pinned) "Unpin" else "Pin") }, leadingIcon = { Icon(Icons.Outlined.PushPin, null) },
                                            onClick = { menuFor = null; onPin(c.id, !c.pinned) })
                                        DropdownMenuItem(text = { Text(if (c.locked) "Unlock" else "Lock") },
                                            leadingIcon = { Icon(if (c.locked) Icons.Outlined.LockOpen else Icons.Outlined.Lock, null) },
                                            onClick = { menuFor = null; onLock(c.id, !c.locked) })
                                        DropdownMenuItem(text = { Text("Rename") }, leadingIcon = { Icon(Icons.Outlined.Edit, null) },
                                            onClick = { menuFor = null; renaming = c })
                                        DropdownMenuItem(text = { Text("Share as Markdown") }, leadingIcon = { Icon(Icons.Outlined.Share, null) },
                                            onClick = { menuFor = null; onShare(c.id) })
                                        DropdownMenuItem(text = { Text(if (c.locked) "Delete (locked)" else "Delete") }, leadingIcon = { Icon(Icons.Outlined.Delete, null) },
                                            enabled = !c.locked, onClick = { menuFor = null; deleting = c })
                                    }
                                }
                            }
                        }
                    }
                }
                if (filtered.isEmpty()) item {
                    Text(if (query.isBlank()) "No chats yet" else "No matches",
                        style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.padding(28.dp))
                }
                if (conversations.isNotEmpty() && !selecting) item(key = "delete-all") {
                    OutlinedButton(
                        onClick = { confirmAll = true }, enabled = conversations.size > lockedCount,
                        colors = ButtonDefaults.outlinedButtonColors(contentColor = MaterialTheme.colorScheme.error),
                        modifier = Modifier.fillMaxWidth().padding(horizontal = 28.dp, vertical = 16.dp),
                    ) {
                        Icon(Icons.Outlined.DeleteSweep, null, Modifier.size(18.dp)); Spacer(Modifier.width(8.dp))
                        Text(if (lockedCount == 0) "Delete all chats" else "Delete all but $lockedCount locked")
                    }
                }
            }
            Row(Modifier.fillMaxWidth().padding(start = 16.dp, end = 8.dp, top = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                val (icon, text, tint) = when (connection) {
                    is Connection.Connecting -> Triple(Icons.Outlined.Cloud, "Connecting…", MaterialTheme.colorScheme.onSurfaceVariant)
                    is Connection.Ok -> Triple(Icons.Outlined.Cloud, "${connection.models} model${if (connection.models == 1) "" else "s"} online", MaterialTheme.colorScheme.onSurfaceVariant)
                    is Connection.Error -> Triple(Icons.Outlined.CloudOff, "Offline", MaterialTheme.colorScheme.error)
                }
                TextButton(onClick = onRefresh) {
                    Icon(icon, null, Modifier.size(18.dp), tint = tint)
                    Spacer(Modifier.width(8.dp))
                    Text(text, color = tint, style = MaterialTheme.typography.labelLarge)
                }
            }
            NavigationDrawerItem(
                label = { Text("Settings") }, icon = { Icon(Icons.Outlined.Settings, null) },
                selected = false, onClick = onSettings, colors = itemColors,
                modifier = Modifier.padding(NavigationDrawerItemDefaults.ItemPadding).padding(bottom = 12.dp),
            )
        }
    }

    renaming?.let { c ->
        var title by rememberSaveable(c.id) { mutableStateOf(c.title) }
        AlertDialog(
            onDismissRequest = { renaming = null }, title = { Text("Rename chat") },
            text = { OutlinedTextField(value = title, onValueChange = { title = it }, singleLine = true, shape = MaterialTheme.shapes.medium, modifier = Modifier.fillMaxWidth()) },
            confirmButton = { Button(onClick = { onRename(c.id, title); renaming = null }) { Text("Save") } },
            dismissButton = { TextButton(onClick = { renaming = null }) { Text("Cancel") } },
        )
    }
    deleting?.let { c ->
        AlertDialog(
            onDismissRequest = { deleting = null }, title = { Text("Delete chat?") },
            text = { Text("\"${c.title}\" and its messages will be removed $where.") },
            confirmButton = { Button(onClick = { onDelete(c.id); deleting = null }) { Text("Delete") } },
            dismissButton = { TextButton(onClick = { deleting = null }) { Text("Cancel") } },
        )
    }
    if (confirmMany) {
        val n = chosen.size
        AlertDialog(
            onDismissRequest = { confirmMany = false }, title = { Text(if (n == 1) "Delete chat?" else "Delete $n chats?") },
            text = { Text((if (n == 1) "\"${chosen.first().title}\" and its messages will be removed $where." else "These $n chats and their messages will be removed $where.") + lockedNote(chosen.count { it.locked })) },
            confirmButton = { Button(onClick = { onDeleteMany(chosen.filter { !it.locked }.map { it.id }); confirmMany = false; stopSelecting() }) { Text("Delete") } },
            dismissButton = { TextButton(onClick = { confirmMany = false }) { Text("Cancel") } },
        )
    }
    if (confirmAll) {
        val n = conversations.size - lockedCount
        AlertDialog(
            onDismissRequest = { confirmAll = false }, title = { Text("Delete all chats?") },
            text = { Text("All $n chat${if (n == 1) "" else "s"} and their messages will be removed $where." + lockedNote(lockedCount) + " Memories and settings are kept.") },
            confirmButton = { Button(onClick = { onDeleteAll(); confirmAll = false; stopSelecting() }) { Text("Delete all") } },
            dismissButton = { TextButton(onClick = { confirmAll = false }) { Text("Cancel") } },
        )
    }
}

/**
 * A chat in the list. NavigationDrawerItem swallows every pointer event in
 * its own clickable surface, so a long press on it never reaches a wrapper;
 * this is the item's look on a row that takes both gestures.
 */
@OptIn(androidx.compose.foundation.ExperimentalFoundationApi::class)
@Composable
private fun ChatRow(title: String, pinned: Boolean, favorite: Boolean, locked: Boolean, selected: Boolean, modifier: Modifier = Modifier, onClick: () -> Unit, onLongClick: () -> Unit) {
    Row(
        modifier.height(56.dp).clip(CircleShape)
            .background(if (selected) MaterialTheme.colorScheme.surfaceContainerHighest else Color.Transparent)
            .combinedClickable(onClick = onClick, onLongClick = onLongClick)
            .padding(start = 16.dp, end = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (favorite) { Icon(Icons.Outlined.Star, null, Modifier.size(16.dp), tint = MaterialTheme.colorScheme.tertiary); Spacer(Modifier.width(8.dp)) }
        if (pinned) { Icon(Icons.Outlined.PushPin, null, Modifier.size(16.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant); Spacer(Modifier.width(8.dp)) }
        Text(title, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyLarge,
            color = if (selected) MaterialTheme.colorScheme.onSurface else MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.weight(1f))
        if (locked) { Spacer(Modifier.width(8.dp)); Icon(Icons.Outlined.Lock, "Locked", Modifier.size(14.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant) }
    }
}

private fun groupLabel(c: ConversationEntity): String {
    if (c.favorite) return "Favorites"
    if (c.pinned) return "Pinned"
    // calendar days, not 24-hour spans: a chat from Monday night is "yesterday" on Tuesday and not on Wednesday morning
    val today = java.time.LocalDate.now()
    val then = java.time.Instant.ofEpochMilli(c.updatedAt).atZone(java.time.ZoneId.systemDefault()).toLocalDate()
    val days = java.time.temporal.ChronoUnit.DAYS.between(then, today)
    return when {
        days <= 0 -> "Today"
        days == 1L -> "Yesterday"
        days < 7 -> "Previous 7 days"
        days < 30 -> "Previous 30 days"
        else -> java.text.SimpleDateFormat("MMMM yyyy", java.util.Locale.getDefault()).format(Date(c.updatedAt))
    }
}
