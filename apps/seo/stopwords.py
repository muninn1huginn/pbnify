"""Function words per language: they never start or end a term and are never a term on their own.

Short lists on purpose (pronouns, prepositions, conjunctions, particles, auxiliaries, the commonest adverbs):
everything else that is merely frequent is pushed down by the background IDF, not by a list.
"""

_WORDS = {
    "en": """a about above after again against all also am an and any are as at be because been before being below
        between both but by can could did do does doing down during each few for from further get got had has have
        having he her here hers him his how i if in into is it its just let me more most my no nor not now of off on
        once only or other our ours out over own same she should so some such than that the their theirs them then
        there these they this those through to too under until up very was we were what when where which while who
        whom why will with would you your yours also may might must shall us one ones lot lots many much via per
        etc vs yes""",
    "uk": """а аби або адже але ах б без би бо був була були було бути в вам вас ваш ваша ваше ваші весь вже ви від
        він вона вони воно все всі всього втім та де для до досі є ж же з за зі й і із інші їх його її йому кожен
        коли котрий кому крім куди ли лише мені мене ми між мій мого може можна на над нам нас наш не нею ним них ні
        ніж но о об однак він от отже по під поки при про проте раз саме себе сей собі так також там те теж ти то
        тобто тож той тому тут у усе усі утім хоч хоча це цей ці цим цих цього чи чим через що щоб щодо як яка які
        який яких якщо якої ця цю цієї має мають буде будуть був дуже більш більше менш вже ще тільки""",
    "ru": """а без более бы был была были было быть в вам вас весь во вот все всё всего вы где да даже для до его
        ее её если есть еще ещё же за и из или им их к как какой когда кто ли либо между меня мне может можно мы на
        над надо наш не него нее неё нет ни них но ну о об однако он она они оно от очень по под при про раз с со
        так также там те тем то того тоже той только том ты у уже хотя чего чей чем что чтобы чье эта эти это этот
        я будет будут который которая которые которых""",
    "pl": """a aby ale bez bo by być był była było były czy dla do gdy gdzie go i ich ile im ja jak jako je jego jej
        jest jeszcze jeśli już każdy kiedy kto która które który ma mają może można mu na nad nam nas nie niż o od
        oraz po pod przez przy się są ta tak także tam te tego tej ten też to tu tylko tym w we więc z za ze że""",
    "de": """aber alle als also am an auch auf aus bei bin bis bist da damit dann das dass dem den der des die dies
        diese dieser dieses doch dort du durch ein eine einem einen einer eines er es für hat hatte hier ich ihr im
        in ist ja jede jedoch kann kein mit muss nach nicht noch nur ob oder ohne sehr sich sie sind so über um und
        uns unter vom von vor war was weil wenn werden wie wir wird wo zu zum zur""",
    "es": """a al algo algunos ante como con contra cual cuando de del desde donde dos el ella ellos en entre era es
        esa ese eso esta este esto están ha hay la las le les lo los más me mi muy no nos o otra otro para pero por
        porque que quien se sea ser si sin sobre son su sus también te tiene todo tu un una uno unos y ya
        puedes puede pueden poder hay cada cuál cuáles qué cómo dónde muy mucho muchos mucha muchas hace hacer
        tienen tener tus nuestro nuestra nuestros vez veces así aquí allí bien solo sólo tanto tan todos
        todas otros otras mismo misma estos estas esos esas aunque luego entonces donde siempre nunca""",
    "fr": """à au aux avec ce ces cette comme dans de des du elle en est et être il ils je la le les leur lui mais
        me même mes moi mon ne nos notre nous on ou où par pas plus pour qu que qui sa se ses si son sont sur ta te
        tes toi ton tu un une vos votre vous y été très aussi""",
    "it": """a al alla alle anche che chi ci come con da dal dalla dei del della delle di e è gli ha hanno i il in
        la le lo loro ma mi molto ne nei nel nella non o per più può quale quando questo quella questa se si sono su
        sua sue suo tra un una uno""",
    "pt": """a ao aos as com como da das de do dos e é ela ele eles em entre era essa esse está foi há isso já mais
        mas me muito na nas não no nos o os ou para pela pelo por que se sem ser seu sua são também tem um uma""",
    "cs": """a aby ale ani by byl být co do i jak jako je jeho její jejich jen jsou k kde když ma mezi mi na nad
        ne než o od po pod pro při s se si tak také to tu u v ve z za že""",
    "ro": """a acest aceasta al ale am ca care ce cu de din după este fi fost iar în la le lor mai nu o pe pentru
        poate prin sau se să si și sunt un una unei unui""",
    "nl": """aan al als bij dan dat de die dit door een en er had heb hebben het hij hoe ik in is je kan maar met
        naar niet nog nu of om ook op over te tot u uit van voor was wat we wel wie wij worden zal ze zich zijn""",
}

STOPWORDS: dict[str, frozenset[str]] = {lang: frozenset(words.split()) for lang, words in _WORDS.items()}


def for_language(lang: str) -> frozenset[str]:
    """The language's list; English is always added (brand and product words are often English)."""
    lang = (lang or "").split("-")[0].lower()
    return STOPWORDS.get(lang, frozenset()) | STOPWORDS["en"]
