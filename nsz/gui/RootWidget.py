from os import scandir
from pathlib import Path
import sys
import threading
from kivy.lang import Builder
from kivy.uix.floatlayout import FloatLayout
from kivy.properties import ObjectProperty
from kivy.app import App
from kivy.uix.popup import Popup
from kivy.uix.scrollview import ScrollView
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.uix.boxlayout import BoxLayout
from kivy.clock import Clock
from nsz.gui.FileDialogs import *
from nsz.gui.AboutDialog import *
from nsz.gui.GuiPath import *
from nsz.PathTools import *
from nsz.nut import Print
from nsz import FileExistingChecks

class KivyLogger:
	def __init__(self, label):
		self.label = label
		self.max_chars = 8192
	def write(self, s):
		Clock.schedule_once(lambda dt: self._append_text(s))
	def _append_text(self, s):
		if len(self.label.text) > self.max_chars:
			self.label.text = self.label.text[-self.max_chars:]
		self.label.text += s.replace('\t', '    ')
	def flush(self):
		pass

class LogTaskPopup(Popup):
	def __init__(self, title, task_func, **kwargs):
		super(LogTaskPopup, self).__init__(title=title, **kwargs)
		self.task_func = task_func
		self.auto_dismiss = False
		self.size_hint = (0.9, 0.9)

		self.content_label = Label(text='', size_hint=(1, None), halign='left', valign='top', markup=True)
		self.content_label.bind(width=lambda instance, value: setattr(instance, 'text_size', (value, None)))
		self.content_label.bind(texture_size=self.content_label.setter('size'))

		scroll = ScrollView(size_hint=(1, 1), do_scroll_x=False)
		scroll.add_widget(self.content_label)

		layout = BoxLayout(orientation='vertical')
		layout.add_widget(scroll)
		self.close_button = Button(text='关闭', size_hint_y=None, height=44)
		self.close_button.bind(on_press=self.dismiss)
		layout.add_widget(self.close_button)

		self.content = layout

	def run(self):
		self.open()
		thread = threading.Thread(target=self._run_task)
		thread.daemon = True
		thread.start()

	def _run_task(self):
		old_stdout = sys.stdout
		old_stderr = sys.stderr
		sys.stdout = KivyLogger(self.content_label)
		sys.stderr = sys.stdout
		try:
			self.task_func()
		except Exception as e:
			Print.error(100, f"Error: {e}")
		finally:
			sys.stdout = old_stdout
			sys.stderr = old_stderr
			Clock.schedule_once(lambda dt: self._on_complete())

	def _on_complete(self):
		self.title += " (完成)"

class RootWidget(FloatLayout):
	loadfile = ObjectProperty(None)
	savefile = ObjectProperty(None)
	text_input = ObjectProperty(None)
	gameList = None

	hardExit = True
	C = False
	D = False
	output = False
	verify = False
	info = False
	titlekeys = False
	extract = False
	create = False

	def __init__(self, gameList, **kwargs):
		Builder.load_file(getGuiPath('layout/RootWidget.kv'))
		super(RootWidget, self).__init__(**kwargs)
		self.ids.inFilesLayout.add_widget(gameList)
		self.gameList = gameList

	def Compress(self):
		def run():
			from nsz.nut import Keys
			if not Keys.keys_loaded:
				Keys.load_default()
			args = self.gameList.get_arguments()
			from nsz.PathTools import expandFiles, isUncompressedGame
			from nsz.FileExistingChecks import CreateTargetDict, AllowedToWriteOutfile, delete_source_file
			from nsz import solidCompressTask, compress
			from multiprocessing import Manager, Process
			from time import sleep
			if hasattr(sys, 'getandroidapilevel'):
				from nsz.ThreadSafeCounterManager import Counter
			else:
				from nsz.ThreadSafeCounterSharedMemory import Counter

			if args.quick_verify:
				args.verify = True

			if args.output:
				argOutFolderToPharse = args.output
				if not argOutFolderToPharse.endswith('/') and not argOutFolderToPharse.endswith('\\'):
					argOutFolderToPharse += "/"
				if not Path(argOutFolderToPharse).is_dir():
					Print.error(103, 'Error: Output directory "{0}" does not exist!'.format(args.output))
					return
			argOutFolder = Path(argOutFolderToPharse).resolve() if args.output else None

			poolManager = Manager()
			statusReport = poolManager.list()
			readyForWork = Counter(poolManager, 0)
			pleaseNoPrint = Counter(poolManager, 0)
			pleaseKillYourself = Counter(poolManager, 0)
			pool = []
			work = poolManager.Queue()
			problems = poolManager.Queue()
			amountOfTastkQueued = Counter(poolManager, 0)
			targetDictNsz = dict()
			targetDictXcz = dict()

			if args.verify and not args.quick_verify and not args.keep:
				Print.info("Warning: --verify requires --keep when used during compression or it will detect removed NDV0 fragments as errors. For compatibility reasons --quick-verify will be automatically used instead to match the command line argument behavior prior to NSZ v4.3.0.")
				args.quick_verify = True
			if args.verify and not args.quick_verify and args.fix_padding:
				Print.info("Warning: --verify and --fix-padding are incompatible with each others. For compatibility reasons --quick-verify will be automatically used instead to match the command line argument behavior prior to NSZ v4.6.0.")
				args.quick_verify = True

			sourceFileToDelete = []
			for f_str in self.gameList.filelist:
				for filePath in expandFiles(Path(f_str)):
					if not isUncompressedGame(filePath):
						continue
					try:
						outFolder = argOutFolder if argOutFolder else filePath.parent.absolute()
						if filePath.suffix == '.nsp':
							if not outFolder in targetDictNsz:
								targetDictNsz[outFolder] = CreateTargetDict(outFolder, args, ".nsz")
							if not AllowedToWriteOutfile(filePath, ".nsz", targetDictNsz[outFolder], args):
								continue
						elif filePath.suffix == '.xci':
							if not outFolder in targetDictXcz:
								targetDictXcz[outFolder] = CreateTargetDict(outFolder, args, ".xcz")
							if not AllowedToWriteOutfile(filePath, ".xcz", targetDictXcz[outFolder], args):
								continue
						compress(filePath, outFolder, args, work, amountOfTastkQueued)
						if args.rm_source:
							sourceFileToDelete.append(filePath)
					except BaseException as e:
						Print.error(104, 'Error while compressing file: %s' % filePath)
						Print.exception()

			parallelTasks = min(args.multi, amountOfTastkQueued.value())
			if parallelTasks < 0:
				parallelTasks = 4

			for i in range(parallelTasks):
				statusReport.append([0, 0, 100, 'Compressing'])
				p = Process(target=solidCompressTask, args=(work, statusReport, readyForWork, pleaseNoPrint, pleaseKillYourself, i, problems))
				p.start()
				pool.append(p)

			last_percentages = [-1.0] * parallelTasks
			while readyForWork.value() < parallelTasks:
				sleep(0.2)
				if pleaseNoPrint.value() > 0:
					continue

				pleaseNoPrint.increment()
				for i in range(parallelTasks):
					compressedRead, compressedWritten, total, currentStep = statusReport[i]
					if total > 0:
						percentage = round((compressedRead / total) * 100, 1)
						if percentage != last_percentages[i]:
							Print.info(f"[Task {i}] {currentStep}: {percentage}%")
							last_percentages[i] = percentage
				pleaseNoPrint.decrement()

			pleaseKillYourself.increment()
			for i in range(readyForWork.value()):
				work.put(None)

			while readyForWork.value() > 0:
				sleep(0.02)

			for filePath in sourceFileToDelete:
				if argOutFolder:
					delete_source_file(filePath, outFolder)
				else:
					delete_source_file(filePath, filePath.parent.absolute())

		LogTaskPopup(title="压缩文件...", task_func=run).run()

	def Decompress(self):
		def run():
			from nsz.nut import Keys
			if not Keys.keys_loaded:
				Keys.load_default()
			args = self.gameList.get_arguments()
			from nsz.PathTools import expandFiles, isCompressedGame, isCompressedGameFile, changeExtension
			from nsz.FileExistingChecks import CreateTargetDict, AllowedToWriteOutfile, delete_source_file
			from nsz.NszDecompressor import decompress as NszDecompress

			if args.output:
				argOutFolderToPharse = args.output
				if not argOutFolderToPharse.endswith('/') and not argOutFolderToPharse.endswith('\\'):
					argOutFolderToPharse += "/"
				if not Path(argOutFolderToPharse).is_dir():
					Print.error(103, 'Error: Output directory "{0}" does not exist!'.format(args.output))
					return
			argOutFolder = Path(argOutFolderToPharse).resolve() if args.output else None

			targetDictNsz = dict()
			targetDictXcz = dict()

			for f_str in self.gameList.filelist:
				for filePath in expandFiles(Path(f_str)):
					if not isCompressedGame(filePath) and not isCompressedGameFile(filePath):
						continue
					try:
						outFolder = argOutFolder if argOutFolder else filePath.parent.absolute()
						if filePath.suffix == '.nsz':
							if not outFolder in targetDictNsz:
								targetDictNsz[outFolder] = CreateTargetDict(outFolder, args, ".nsp")
							if not AllowedToWriteOutfile(filePath, ".nsp", targetDictNsz[outFolder], args):
								continue
						elif filePath.suffix == '.xcz':
							if not outFolder in targetDictXcz:
								targetDictXcz[outFolder] = CreateTargetDict(outFolder, args, ".xci")
							if not AllowedToWriteOutfile(filePath, ".xci", targetDictXcz[outFolder], args):
								continue
						elif filePath.suffix == '.ncz':
							outFile = Path(changeExtension(outFolder.joinpath(filePath.name), ".nca"))
							if not args.overwrite and outFile.is_file():
								Print.warning('A file with the same output name already exists.')
								continue
						NszDecompress(filePath, outFolder, args.fix_padding, None)
						if args.rm_source:
							delete_source_file(filePath, outFolder)
					except BaseException as e:
						Print.error(105, 'Error while decompressing file: {0}'.format(filePath))
						Print.exception()

		LogTaskPopup(title="解压文件...", task_func=run).run()

	def Verify(self):
		def run():
			from nsz.nut import Keys
			if not Keys.keys_loaded:
				Keys.load_default()
			args = self.gameList.get_arguments()
			from nsz.NszDecompressor import verify as NszVerify
			from nsz.PathTools import expandFiles, getExtensionName, isGame
			for f_str in self.gameList.filelist:
				for filePath in expandFiles(Path(f_str)):
					try:
						if isGame(filePath):
							Print.info("[VERIFY {0}] {1}".format(getExtensionName(filePath), filePath.name))
							NszVerify(filePath, args.fix_padding, True, True, None, None, None)
					except BaseException as e:
						Print.error(106, 'Error while verifying file: {0}'.format(filePath))
						Print.exception()
		LogTaskPopup(title="校验文件...", task_func=run).run()

	def Info(self):
		def run():
			from nsz.nut import Keys
			if not Keys.keys_loaded:
				Keys.load_default()
			from nsz.Fs import factory
			from nsz.PathTools import expandFiles
			args = self.gameList.get_arguments()
			for f_str in self.gameList.filelist:
				for filePath in expandFiles(Path(f_str)):
					filePath_str = str(filePath)
					Print.info('Info for "{0}"'.format(filePath_str))
					container = factory(filePath)
					container.open(filePath_str, 'rb')
					container.printInfo(args.depth+1)
					container.close()

		LogTaskPopup(title="文件信息", task_func=run).run()

	def Titlekeys(self):
		def run():
			from nsz.nut import Keys
			if not Keys.keys_loaded:
				Keys.load_default()
			from nsz.ExtractTitlekeys import extractTitlekeys
			extractTitlekeys(self.gameList.filelist)

		LogTaskPopup(title="提取 Titlekeys...", task_func=run).run()

	def Extract(self):
		def run():
			from nsz.nut import Keys
			if not Keys.keys_loaded:
				Keys.load_default()
			args = self.gameList.get_arguments()
			from nsz.Fs import factory
			from nsz.PathTools import expandFiles, isXciXcz
			if args.output:
				argOutFolderToPharse = args.output
				if not argOutFolderToPharse.endswith('/') and not argOutFolderToPharse.endswith('\\'):
					argOutFolderToPharse += "/"
				if not Path(argOutFolderToPharse).is_dir():
					Print.error(103, 'Error: Output directory "{0}" does not exist!'.format(args.output))
					return
			argOutFolder = Path(argOutFolderToPharse).resolve() if args.output else None
			for f_str in self.gameList.filelist:
				for filePath in expandFiles(Path(f_str)):
					filePath_str = str(filePath)
					outFolder = argOutFolder.joinpath(filePath.stem) if argOutFolder else filePath.parent.absolute().joinpath(filePath.stem)
					Print.info('Extracting "{0}" to {1}'.format(filePath_str, outFolder))
					container = factory(filePath)
					container.open(filePath_str, 'rb')
					if isXciXcz(filePath):
						for hfs0 in container.hfs0:
							secureIn = hfs0
							secureIn.unpack(outFolder.joinpath(hfs0._path), args.extractregex)
					else:
						container.unpack(outFolder, args.extractregex)
					container.close()
		LogTaskPopup(title="解包文件...", task_func=run).run()

	def dismissPopup(self):
		self._popup.dismiss()

	def showInputFileFolderDialog(self):
		filter = ['*.nsp', '*.nsz', '*.xci', '*.xcz', '*.ncz']
		content = OpenFileDialog(load=self.setInputFileFolder, cancel=self.dismissPopup, filters=filter)
		self._popup = Popup(title="输入文件/文件夹", content=content, size_hint=(0.9, 0.9))
		self._popup.open()

	def showOutputFileFolderDialog(self):
		content = OpenFileDialog(load=self.setOutputFileFolder, cancel=self.dismissPopup, filters=[self.showNoFiles])
		self._popup = Popup(title="输出文件/文件夹", content=content, size_hint=(0.9, 0.9))
		self._popup.open()

	def showNoFiles(self, foldername, filename):
		return False

	def setInputFileFolder(self, rawPath, filename):
		if len(filename) == 0:
			return
		path = Path(rawPath).joinpath(filename[0])
		if len(filename) == 1:
			self.gameList.addFiles(path)
		else:
			for file in filename[1:]:
				filepath = path.joinpath(file)
				self.gameList.addFiles(filepath)
		self.dismissPopup()

	def setOutputFileFolder(self, path, filename):
		self.output = path
		Print.info("Set --output to {0}".format(self.output))
		self.dismissPopup()

	def showAboutDialog(self):
		content = AboutDialog(cancel=self.dismissPopup)
		self._popup = Popup(title="关于", content=content, auto_dismiss=False, size_hint=(0.9, 0.9))
		self._popup.open()

	def get_arguments(self):
		from kivy.app import App
		from nsz.gui.NSZ_GUI import arguments
		app = App.get_running_app()
		return arguments(app.config, app.rootWidget)
