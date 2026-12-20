"""Made-up calls for bench/meeting_bench.py. TUNE and TEST: eight kinds, one of each; on 19 Dec 2026 wording was chosen on both.
FRESH: five calls written before that and not looked at while it was chosen.

One turn per line, "who: text  #label". The user is always Sam. who: them (the others; them2 is a second voice, and so on),
me (Sam), room (another voice at Sam's desk), echo (the others' words, heard again by Sam's microphone). Labels:
  #user    asks Sam: a card is wanted            #part    the first half of the next turn
  #all     asks everyone: a card is fine, none is fine too
  #term #number  a term to explain, a number that is wrong: a card is fine, none is fine too
Without a label a card is needless.
"""
from __future__ import annotations

TUNE, TEST, FRESH = {}, {}, {}

TUNE["english"] = ("Release planning", """
them: Okay, I think we are all here, let us get started.
them: First the release. The new version went to ten percent of the users on Monday.
them: The crash rate stayed flat, so that is good news.
me: Good to hear.
them: Priya, did support get any complaints since Monday?
them2: A few, mostly about the new menu, nothing serious.
them: Okay. Sam, when can the search fix be ready?  #user
me: I need two more days for it, so Wednesday evening.
them: Wednesday works for us.
them: The next point is the budget for the test devices.
them: We have about three thousand left for this quarter.
them: We bought four phones for two hundred each, so that was six hundred dollars.  #number
me: Right.
them: Alex will order two more tablets this week.
them: I would also like to talk about the incident from last Friday.
them: The database ran out of connections around nine in the evening.
them: It took us forty minutes to notice, which is too long.
them: What went wrong with the alerts, Sam, do you know?  #user
me: The threshold was set too high after the migration, we have lowered it.
them: Good, thank you.
them: Jordan wants to add idempotency keys to the payment calls.  #term
them: I think that is a reasonable idea, let us put it on the list.
them: Does anyone see a risk in shipping on a Thursday?  #all
them2: Not from my side.
me: No, Thursday is fine.
them: Then we ship on Thursday.
them: Maya, will you write the release notes?
them3: Sure, I will have them ready by Wednesday.
them: And could you send me your list of open bugs after this?  #user
me: Yes, I will send it right after the call.
them: Perfect. That was everything from my side.
them: Thanks everyone, talk to you next week.
""")

TEST["english"] = ("Northwind account review", """
them: Morning all, shall we go through the Northwind account?
them: They renewed in March and the usage has gone up since then.
them: Their team is now about sixty people.
me: Yes, they added two offices.
them: Their main complaint is that the export takes too long.
them: Sam, could you tell us why the export is so slow?  #user
me: It builds the whole file in memory first, we are changing that.
them: Understood. They also asked about single sign-on.
them: Alex, is that on your plan for this quarter?
them2: It is planned, but not before May.
them: Okay, I will tell them May.
them: The contract is twelve months at five hundred a month, so five thousand a year.  #number
me: Okay.
them: Their new head of IT starts next week.
them: He used to work at Contoso, he knows our product well.
them: He sent a long list of questions about security.
them: He wants to know if we have a SOC 2 Type II report.  #term
them: I can forward the list later today.
them2: I have seen it already, it is fairly standard.
them: How long would your team need to answer that list?  #user
me: About a week, if legal helps with two of the questions.
them: A week is fine, I will let him know.
them: Then there is the invoice from January.
them: It was paid last Tuesday, so we can close that point.
them: I was going to ask you something else, Sam, what was the name  #part
them: of the tool you showed us for the load tests?  #user
me: I will look it up and send it to you.
them: Great. Priya, can you book the next review with them?
them3: I will do it this afternoon.
them: What does everybody think about visiting them in June?  #all
them2: I like the idea.
me: Me too.
them: Good, then we plan for June. Bye everyone.
""")

TUNE["arabic"] = ("اجتماع المشروع", """
them: السلام عليكم جميعاً، خلونا نبدأ.
me: وعليكم السلام.
them: أول نقطة هي موعد إطلاق التطبيق.
them: الفريق خلص أغلب الشاشات الأسبوع الماضي.
them: سام، متى تقدر تخلص صفحة الدفع؟  #user
me: أحتاج ثلاثة أيام تقريباً.
them: ممتاز، هذا يناسبنا.
them: النقطة الثانية هي التسويق.
them: عندنا حملة صغيرة تبدأ يوم الأحد.
them: بريا، هل الصور جاهزة؟
them2: نعم، أرسلتها أمس لفريق التصميم.
them: طيب، شكراً بريا.
them: ميزانية الحملة ألف دولار في الأسبوع، يعني لثلاثة أسابيع ألفين دولار.  #number
me: تمام.
them: العميل طلب أيضاً نسخة باللغة الإنجليزية.
them: أعتقد أنها تحتاج أسبوعاً إضافياً.
them: ما رأيك يا سام، هل نقدر نسلم النسختين مع بعض؟  #user
me: الأفضل نبدأ بالعربية ثم الإنجليزية بعدها بأسبوع.
them: فكرة جيدة.
them: سنخبر العميل بذلك اليوم.
them: آخر شيء، الاجتماع القادم سيكون يوم الاثنين.
them: شكراً لكم جميعاً، مع السلامة.
me: مع السلامة.
""")

TEST["arabic"] = ("مراجعة العقد", """
them: صباح الخير، هل الصوت واضح؟
me: نعم، واضح.
them: اليوم نراجع عقد الصيانة مع الشركة الجديدة.
them: العقد مدته سنة واحدة ويبدأ من أول الشهر.
them: الشركة عندها خبرة جيدة في هذا المجال.
them: أليكس، هل وصلك رد من المحامي؟
them2: وصلني أمس، عنده ملاحظتان بسيطتان فقط.
them: جيد، نعدلهم ونرسل النسخة النهائية.
them: سام، كم جهاز عندكم في المكتب الآن يحتاج صيانة؟  #user
me: عندنا حوالي أربعين جهازاً.
them: أربعون جهازاً، سجلتها.
them: الشركة تطلب دفعة أولى بنسبة عشرين في المئة.
them: هذا طبيعي في مثل هذه العقود.
them: وفيه بند عن القوة القاهرة لازم ننتبه له.  #term
them2: المحامي قال إن صيغته مقبولة.
them: ومن سيكون المسؤول عن التواصل معهم من فريقك يا سام؟  #user
me: سأكون أنا المسؤول في البداية.
them: ممتاز.
them: الزيارة الأولى ستكون الأسبوع القادم.
them: مايا ستجهز قائمة الغرف.
them3: نعم، سأرسلها غداً.
them: شكراً للجميع، نلتقي الأسبوع القادم.
""")

TUNE["mixed"] = ("Sync with the Madrid team", """
them: Hola a todos, hello everyone, can you hear us?
me: Yes, we hear you well.
them: Perfecto. Empezamos con el almacén, then we switch to English for the app.
them: El almacén nuevo abre el lunes y ya tenemos todo el equipo.
them: Priya, ¿llegaron las cajas de Lisboa?
them2: Sí, llegaron ayer por la tarde.
them: Muy bien. Now the app. The scanner works on the new phones.
them: We still see a small delay when the network is weak.
them: Sam, ¿cuándo puedes mirar ese problema con el escáner?  #user
me: I can look at it tomorrow morning.
them: Genial, gracias.
them: Los camiones salen a las seis y llegan a las ocho, son tres horas de viaje.  #number
me: Okay.
them: We also want to print the labels in both languages.
them: Alex is testing the printer today.
them: Is it possible for you to add a Spanish field to the label, Sam?  #user
me: Yes, that is a small change, I can do it this week.
them: Estupendo.
them: Para el albarán usamos el formato de siempre.  #term
them: The old format works for everybody here.
them: Nos vemos el jueves, see you on Thursday.
me: See you, bye.
""")

TEST["mixed"] = ("Dubai and London catch up", """
them: Good morning from London, صباح الخير.
me: Good morning, صباح النور.
them: Let me start with the shop. Sales were good last weekend.
them: المبيعات ارتفعت عشرة في المئة عن الأسبوع الماضي.
them: That is mostly because of the new window.
them: مايا، هل عندك صور للواجهة الجديدة؟
them2: Yes, I will put them in the shared folder.
them: شكراً. Next is the loyalty card.
them: Sam, هل النظام الجديد يدعم نقاط الولاء؟  #user
me: It does, but we have to switch it on for each shop.
them: ممتاز, then we try it in one shop first.
them: The rent goes from one thousand to twelve hundred, that is a thirty percent increase.  #number
me: I see.
them: صاحب المحل يريد الجواب قبل نهاية الشهر.
them: Alex will talk to him on Wednesday.
them: How many tills do you think we need for the second floor, Sam?  #user
me: Two should be enough to begin with.
them: طيب، اثنان.
them: The carpet comes on Friday.
them: We close the shop for half a day.
them: That is all from us, شكراً جزيلاً.
me: Thank you, bye.
""")

TUNE["no_spaces"] = ("产品周会", """
them: 大家早上好，我们开始吧。
me: 早上好。
them: 上周的新版本已经发布了。
them: 用户的反馈总体不错。
them: 有几个人说登录页面有点慢。
them: Sam，登录慢的问题你什么时候能修好？  #user
me: 大概这周四可以修好。
them: 好的，那就周四。
them: 接下来讲一下市场活动。
them: 我们下个月要参加一个展会。
them: Priya，展台的设计完成了吗？
them2: 完成了，昨天已经发给印刷厂了。
them: 很好，辛苦了。
them: 展台费用是每天两千，三天一共五千。  #number
me: 嗯。
them: 酒店已经订好了，离会场很近。
them: 我们需要两个人做演示。
them: 你能不能在展会上做一个十分钟的演示，Sam？  #user
me: 可以，我准备一下。
them: 太好了。
them: 下周一之前请大家把报告发给我。
them: 今天就到这里，谢谢大家。
""")

TEST["no_spaces"] = ("定例ミーティング", """
them: おはようございます、では始めましょう。
me: おはようございます。
them: まず、先週の売上から報告します。
them: 売上は予定通りで、特に問題はありません。
them: 新しいお客様が三社増えました。
them: Alexさん、契約書はもう送りましたか。
them2: はい、昨日の夕方に送りました。
them: ありがとうございます。
them: Samさん、新しいサーバーの準備はどこまで進んでいますか。  #user
me: 八割ほど終わっていて、金曜日には完了します。
them: わかりました、金曜日ですね。
them: 次は、倉庫の引っ越しの話です。
them: 引っ越しは来月の十日に決まりました。
them: 当日はシステムを二時間止めます。
them: そのためにブルーグリーンデプロイを使う予定です。  #term
them: 業者さんとは来週打ち合わせをします。
them: 停止時間をもっと短くする方法はありますか、Samさんはどう思いますか。  #user
me: 事前にデータをコピーしておけば、三十分くらいにできます。
them: それはいいですね、そうしましょう。
them: お昼は新しいお店に行きませんか、とAlexさんが言っていました。
them: では、今日は以上です。お疲れさまでした。
me: お疲れさまでした。
""")

TUNE["lecture"] = ("Introduction to networks", """
them: Welcome back. Today we look at how a packet finds its way through a network.
them: Think of a letter. You write an address, and the post office decides the route.
them: A router does the same thing with packets.
them: Every router keeps a table of the networks it knows.
them: When a packet arrives, it looks for the best match in the table.
them: What happens when there is no match? Then the packet goes to the default route.
them: So far so good.
them: The tables are not written by hand, the routers talk to each other.
them: One common way to do that is the Border Gateway Protocol.  #term
them: It connects the large networks of the internet.
them: Why is that interesting? Because one wrong message can take a country offline.
them: It has happened several times.
them: Let us look at an example on the next slide.
them: Here you see four networks, A, B, C and D.
them: A wants to send something to D.
them: It has two ways, over B or over C.
them: The way over B has two hops, the way over C has three.
them: Normally the shorter way wins.
them: But the owner of A can prefer C, for example because it is cheaper.
them: We will practise this in the exercise on Friday.
them: Please read chapter four until then.
them: Next week we talk about names and addresses.
them: Thank you, see you on Friday.
""")

TEST["lecture"] = ("History of bread", """
them: Good evening and thank you for coming to this talk.
them: Bread is one of the oldest foods that people prepare.
them: The first breads were flat and had no yeast.
them: Who discovered yeast? We do not know, it was probably an accident.
them: Somebody left the dough in the sun for a day.
them: It started to rise, and the bread became light.
them: In Egypt people baked many kinds of bread.
them: Workers were even paid with bread and beer.
them: The grain at that time was mostly emmer.  #term
them: Later the Romans built large public bakeries.
them: A city like Rome needed a great amount of grain every day.
them: The grain came by ship from the south.
them: When the ships were late, there was trouble in the streets.
them: In the middle ages every village had a common oven.
them: You can still see some of these ovens today.
them: What changed in the nineteenth century? The steel roller mill.
them: White flour became cheap, and everybody wanted white bread.
them: Only later did people notice what was missing in it.
them: Today the old kinds of grain are coming back.
them: Small bakeries experiment with long resting times.
them: The taste becomes deeper, and the bread stays fresh longer.
them: I have brought some samples for later.
them: Thank you very much for listening.
""")

TUNE["small_talk"] = ("Coffee break", """
them: Hey, good to see you again.
me: Hey, good to see you too.
them: It has been raining here all week.
me: Same here, I have not seen the sun since Sunday.
them: We went to the lake before it started, that was lovely.
them: The kids were swimming even though the water was freezing.
me: That sounds like fun.
them: They slept the whole way home.
them: My neighbour got a puppy, it barks at everything.
me: Oh no.
them: It is very cute though.
them: I tried that new pizza place by the station.
me: I have walked past it a few times.
them: The crust was great, but it was very loud inside.
them: I will go again at lunch time, it is quieter then.
me: Good plan.
them: Anyway, I need another coffee.
them: I will be right back.
me: Take your time.
them: The weekend is almost here, thank goodness.
me: True.
""")

TEST["small_talk"] = ("Friday hangout", """
them: Cheers everyone, happy Friday.
me: Cheers.
them: What a week, I am so glad it is over.
me: Yes, it was a long one.
them: I finally finished that series everybody talks about.
them: The last episode was a bit strange, but I liked it.
me: I have only seen the first season.
them: Then I will not say anything.
them: My sister is moving into her new flat tomorrow.
them: I promised to carry boxes the whole day.
me: Your poor back.
them: She said there will be cake.
them: The cat does not like the boxes at all, it hides behind the sofa.
me: Cats hate changes.
them: The trains were late again this morning.
them: I stood there for half an hour in the wind.
me: That is annoying.
them: At least I had my book with me.
them: It is about a man who walks across Japan.
me: That sounds nice.
them: I could never walk that far.
them: Okay, my dinner is ready, have a great weekend.
me: You too, bye.
""")

TUNE["loudspeaker"] = ("Kitchen renovation", """
them: Hello, I have the plans for the kitchen in front of me.
echo: Hello, I have the plans for the kitchen in front of me.
me: Great, I have them open too.
them: The sink moves to the window side.
echo: the sink moves to the window side
them: The electrician comes on the third of May.
echo: The electrician comes on the third May.
room: Do you want some tea?
them: Sam, which colour did you choose for the cupboards?  #user
echo: Sam which color did you choose for the cupboards
me: We took the light grey one.
them: Light grey, good, I will order it.
echo: light grey good I will order it
them: The tiles are in stock, so there is no waiting time.
echo: The tiles are in stock so there's no waiting time.
room: The tea is ready.
them: The floor needs two days to dry.
echo: The floor needs two days to dry.
them: Can you move out of the kitchen for a week in May?  #user
echo: can you move out of the kitchen for a week in May
me: Yes, we can stay with my parents.
them: Wonderful, that makes it much easier.
echo: Wonderful that makes it much easier.
them: I will send you the final offer tonight.
echo: I'll send you the final offer tonight.
""")

TEST["loudspeaker"] = ("Trip to the mountains", """
them: Hi Sam, I am looking at the cabins right now.
echo: Hi Sam I am looking at the cabins right now.
me: Nice, did you find something?
them: There is one with four beds close to the lift.
echo: There is one with four beds close to the lift.
them: It has a small kitchen and a fireplace.
echo: it has a small kitchen and a fireplace
room: Is that Maya on the phone?
them: The price is ninety a night, so for five nights that is three hundred and fifty.  #number
echo: The price is 90 a night so for five nights that is 350.
them: Jordan wants to bring the dog.
echo: Jordan wants to bring the dog.
them: The owner said that is no problem.
echo: The owner said that's no problem.
them: Do you still have the snow chains for your car?  #user
echo: do you still have the snow chains for your car
me: I do, they are in the basement.
them: Perfect, then we take your car.
echo: Perfect then we take your car.
room: Dinner in ten minutes.
them: The forecast says snow from Tuesday.
echo: The forecast says snow from Tuesday.
them: What time can you pick us up on Saturday, Sam?  #user
echo: What time can you pick us up on Saturday Sam?
me: Around eight in the morning.
them: Eight is good. See you on Saturday.
echo: Eight is good see you on Saturday.
""")

TUNE["others_ask_each_other"] = ("Warehouse handover", """
them: Alex, did you count the pallets this morning?
them2: Yes, there are forty two of them.
them: And are the broken ones already sorted out?
them2: Not yet, I will do that after lunch.
them: Okay. Priya, what did the driver say about the delay?
them3: He was stuck at the border for three hours.
them: Is he going to make it today?
them3: He thinks he will be here around six.
them: Who is going to open the gate for him?
them2: I can stay until seven, no problem.
them: Thanks Alex, that helps a lot.
them: Priya, could you tell the front desk as well?
them3: I have already sent them a message.
them: Great. What about the forklift, is it repaired?
them3: The mechanic was here yesterday, it works again.
them: Good, how much was it?
them3: He will send the invoice next week.
them: Sam, are you fine with this plan?  #user
me: Yes, sounds good to me.
them: Then let us move on.
them: Alex, where did you put the spare keys?
them2: They are in the top drawer.
them: Perfect, that is all.
""")

TEST["others_ask_each_other"] = ("Interview debrief", """
them: Maya, how did you like the first candidate?
them2: I liked her a lot, she was very clear.
them: Did she talk about her last project?
them2: Yes, she led a team of five for two years.
them: And what about the second one, Jordan?
them2: He was nervous, but his test was the best of all.
them: How good was it?
them2: He solved every task, and he was faster than the others.
them: Would you invite him again?
them2: I would, for a second talk with the whole team.
them: Priya, what do you think?
them3: I agree, he deserves a second chance.
them: Do we have a room for Thursday?
them3: The big one is free in the afternoon.
them: Can you book it, Maya?
them2: Done.
them: And Sam, would you join that second talk as well?  #user
me: Yes, if it is after two o'clock.
them: It is at three, so that fits.
them: Who writes to the candidates?
them3: I will do that today.
them: Thank you Priya, then we are finished here.
them: Enjoy your lunch, everyone.
""")

FRESH["others_plan_a_fair"] = ("Trade fair", """
them: Jordan, is the stand ordered?
them2: Yes, the one near the entrance.
them: How big is it?
them2: Twelve square metres.
them: That is enough for us, isn't it, Maya?
them3: I think so, if we leave the second table at home.
them: And who brings the screen?
them2: I can take it in my car.
them: Good. Do we have the new brochures already?
them3: They come from the printer on Tuesday.
them: Sam, can you bring the samples from the workshop?  #user
me: Yes, I will put them in the van.
them: Great. Maya, would you book the hotel for the three of us?
them3: I will do it tonight.
them: What did it cost last year?
them3: About ninety a night.
them: Fine, then take the same one again.
them: Does anybody have a question left?  #all
them2: No, all clear here.
them: Then see you on Wednesday.
""")
FRESH["others_discuss_in_spanish"] = ("Reunión de la tienda", """
them: Priya, ¿cuántas camisas quedan en el almacén?
them2: Quedan unas doscientas, sobre todo de la talla grande.
them: ¿Y las chaquetas?
them2: De esas solo quedan quince.
them: Entonces hay que pedir más. ¿Cuánto tarda el proveedor, Alex?
them3: Normalmente dos semanas, pero ahora van más lentos.
them: ¿Puedes llamarle hoy?
them3: Sí, le llamo después de comer.
them: Perfecto. Sam, ¿cuándo estará lista la página con las ofertas?  #user
me: Creo que el jueves por la tarde.
them: Muy bien, así llegamos al fin de semana.
them: Priya, ¿tú haces las fotos?
them2: Sí, ya he reservado la cámara.
them: Qué bien, pues seguimos así.
""")
FRESH["asked_without_a_name"] = ("Catch up with Maya", """
them: Hi Sam, good to hear you.
me: Hi Maya, good to hear you too.
them: How was your trip?  #part
me: Long, but very nice.
them: I have looked at your draft for the newsletter.
them: The first page is good, the second one is a bit long.
them: Could you cut it down to half a page?  #user
me: Sure, I can do that.
them: And which picture do you want on the front?  #user
me: The one with the bridge.
them: Nice, I like that one too.
them: I will send it to Jordan for the layout.
them: He needs about two days for it.
them: When can I have the shorter version?  #user
me: Tomorrow before noon.
them: Wonderful, that is early enough.
them: Then I wish you a good evening.
""")
FRESH["a_teacher_and_a_parent_group"] = ("School garden", """
them: Welcome everybody, I will be quick tonight.
them: The garden needs a new fence and some soil.
them: The fence costs eight hundred, the soil two hundred, so nine hundred together.  #number
them: The school pays half of it.
them: Alex, did you ask the city for the rest?
them2: I did, they want to see a plan first.
them: Who could draw one?
them3: My sister is a gardener, I can ask her.
them: That would be lovely, thank you.
them: Priya, are the children allowed to plant things themselves?
them4: Yes, the older ones, with a teacher beside them.
them: Good. Sam, would you help us with the fence on a Saturday?  #user
me: Yes, if it is not the first one in March.
them: We will find another one.
them: How long does a fence like that last?
them3: Ten years, if you paint it.
them: Then that is decided.
""")
FRESH["hand_over_to_support"] = ("Support handover", """
them: Jordan, where are we with the tickets from last week?
them2: Eleven are closed, three are still waiting for an answer.
them: Which ones are those?
them2: The two from the hotel and the one about the invoices.
them: Can you call the hotel again?
them2: I tried twice, I will try in the afternoon.
them: Maya, what about the invoices?
them3: We found the mistake, it was the rounding.
them: Is it fixed for everybody now?
them3: For everybody except the old accounts.
them3: We should roll it out with a canary release, then nobody is hurt.  #term
them2: Sounds good to me.
them: Sam, what do you need from us to finish the old accounts?  #user
me: Just a list of their numbers.
them: You will get it from Jordan.
them2: I can send it in ten minutes.
them: Thanks, that is everything for today.
""")
